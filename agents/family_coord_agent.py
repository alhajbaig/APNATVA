"""Agent 5 (ACTIVE) — Family Coordination Agent (Phase 6).

Handles:
- Approval-gated co-caregiver linking via existing elder's APN-XXXX login ID.
- Zero privacy leaks: pending/declined/removed caregivers see ZERO elder medical data.
- Shift handovers between approved family caregivers (create, acknowledge, complete).
- Caregiver team task assignment across approved members.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from services.audit_logger import log_agent_action
from services.auth_helpers import (
    MAX_ELDERS_PER_CAREGIVER,
    caregiver_owns_elder,
    get_approved_caregiver_user_ids,
    get_caregiver_elders,
    get_caregiver_row_for_user,
    is_primary_caregiver_for_elder,
)
from services.notifier import notify_caregiver

FAMILY_COORD_AGENT_NAME = "Family Coordination Agent"


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def request_co_caregiver_access(
    conn: sqlite3.Connection,
    *,
    requester_user_id: int,
    requester_name: str,
    login_code: str,
    relationship: str = "Family Member",
) -> dict[str, Any]:
    """Send an approval-gated join request using an elder's APN-XXXX code.

    STRICT PRIVACY RULE: Never return the elder's full name, phone, medicines,
    tasks, medical notes, or alerts in this response.
    """
    code = str(login_code or "").strip().upper()
    rel = str(relationship or "Family Member").strip()[:40] or "Family Member"
    if not code:
        return {"ok": False, "status_code": 400, "error": "Please enter the elder's Login ID (e.g., APN-XXXX)."}

    # Check requester hasn't hit max 3 approved elders
    approved_elders = get_caregiver_elders(conn, requester_user_id)
    if len(approved_elders) >= MAX_ELDERS_PER_CAREGIVER:
        return {
            "ok": False,
            "status_code": 400,
            "error": f"You already manage {MAX_ELDERS_PER_CAREGIVER}/{MAX_ELDERS_PER_CAREGIVER} approved elders.",
        }

    ep = conn.execute(
        """
        SELECT ep.id AS elderly_id, ep.primary_caregiver_id, ep.display_name, u.login_code
        FROM elderly_profiles ep
        JOIN users u ON u.id = ep.user_id
        WHERE UPPER(u.login_code) = UPPER(?) AND u.role = 'elderly' AND u.is_active = 1
        LIMIT 1
        """,
        (code,),
    ).fetchone()
    if ep is None:
        return {"ok": False, "status_code": 404, "error": "No elder account found with that Login ID."}

    elderly_id = int(ep["elderly_id"])
    primary_uid = int(ep["primary_caregiver_id"]) if ep["primary_caregiver_id"] else None
    if primary_uid == int(requester_user_id):
        return {"ok": False, "status_code": 400, "error": "You are already the Primary Caregiver for this elder."}

    existing_cg = conn.execute(
        "SELECT id FROM caregivers WHERE user_id = ? AND elderly_id = ? LIMIT 1",
        (requester_user_id, elderly_id),
    ).fetchone()

    now = _now_iso()
    try:
        conn.execute("BEGIN")
        if existing_cg:
            cg_link_id = int(existing_cg["id"])
            ec_row = conn.execute(
                "SELECT id, status, role FROM elder_caregivers WHERE elderly_id = ? AND caregiver_id = ?",
                (elderly_id, cg_link_id),
            ).fetchone()
            if ec_row:
                if ec_row["status"] == "approved":
                    conn.rollback()
                    return {"ok": False, "status_code": 409, "error": "You already have approved access to this elder."}
                if ec_row["status"] == "pending":
                    conn.rollback()
                    return {
                        "ok": True,
                        "already_pending": True,
                        "status": "pending",
                        "login_code": ep["login_code"],
                        "message": "Your access request is already pending approval by the Primary Caregiver.",
                    }
                # Previously declined/removed -> allow fresh pending request
                conn.execute(
                    """
                    UPDATE elder_caregivers
                    SET status = 'pending', requested_at = ?, responded_at = NULL, responded_by = NULL
                    WHERE id = ?
                    """,
                    (now, int(ec_row["id"])),
                )
                conn.execute(
                    "UPDATE caregivers SET relationship = ?, can_approve_meds = 0, updated_at = ? WHERE id = ?",
                    (rel, now, cg_link_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO elder_caregivers (elderly_id, caregiver_id, role, status, requested_at)
                    VALUES (?, ?, 'co_caregiver', 'pending', ?)
                    """,
                    (elderly_id, cg_link_id, now),
                )
        else:
            cg_cur = conn.execute(
                """
                INSERT INTO caregivers (
                    user_id, elderly_id, relationship, is_primary, can_approve_meds,
                    availability_status, created_at, updated_at
                )
                VALUES (?, ?, ?, 0, 0, 'available', ?, ?)
                """,
                (requester_user_id, elderly_id, rel, now, now),
            )
            cg_link_id = int(cg_cur.lastrowid)
            conn.execute(
                """
                INSERT INTO elder_caregivers (elderly_id, caregiver_id, role, status, requested_at)
                VALUES (?, ?, 'co_caregiver', 'pending', ?)
                """,
                (elderly_id, cg_link_id, now),
            )

        if primary_uid:
            notify_caregiver(
                conn,
                recipient_user_id=primary_uid,
                elderly_id=elderly_id,
                notification_type="system",
                notif_type="co_caregiver_request",
                title=f"Access Request: {requester_name}",
                message=f"{requester_name} ({rel}) requested co-caregiver access for {ep['display_name']} ({ep['login_code']}). Review in Family & Handovers.",
                channel="in_app",
                priority="high",
                related_table="elder_caregivers",
                related_record_id=elderly_id,
                created_at=now,
            )

        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=FAMILY_COORD_AGENT_NAME,
            action_type="co_caregiver_requested",
            summary=f"{requester_name} ({rel}) requested co-caregiver access for {ep['login_code']}.",
            related_table="elder_caregivers",
            related_record_id=cg_link_id,
            metadata={"requester_user_id": int(requester_user_id), "relationship": rel, "requires_approval": 1},
            status="pending",
            created_at=now,
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "status_code": 500, "error": f"Database error: {exc}"}

    return {
        "ok": True,
        "already_pending": False,
        "status": "pending",
        "login_code": ep["login_code"],
        "message": "Access request sent to the Primary Caregiver. You will see details only after approval.",
    }


def list_requests_for_caregiver(conn: sqlite3.Connection, caregiver_user_id: int) -> dict[str, Any]:
    """Return incoming pending requests (for Primary Caregiver) and privacy-safe outgoing requests."""
    incoming_rows = conn.execute(
        """
        SELECT
            ec.id, ec.elderly_id, ec.caregiver_id, ec.role, ec.status, ec.requested_at,
            ep.display_name AS elder_display_name,
            eu.login_code AS elder_login_code,
            ru.id AS requester_user_id,
            ru.full_name AS requester_name,
            ru.email AS requester_email,
            ru.phone AS requester_phone,
            c.relationship
        FROM elder_caregivers ec
        JOIN elderly_profiles ep ON ep.id = ec.elderly_id
        JOIN users eu ON eu.id = ep.user_id
        JOIN caregivers c ON c.id = ec.caregiver_id
        JOIN users ru ON ru.id = c.user_id
        WHERE ec.status = 'pending'
          AND ep.primary_caregiver_id = ?
        ORDER BY ec.requested_at ASC, ec.id ASC
        """,
        (caregiver_user_id,),
    ).fetchall()

    # Outgoing requests: STRICTLY NO elder name/medical info while unapproved!
    outgoing_rows = conn.execute(
        """
        SELECT
            ec.id, ec.status, ec.requested_at, ec.responded_at,
            eu.login_code AS elder_login_code,
            c.relationship
        FROM elder_caregivers ec
        JOIN caregivers c ON c.id = ec.caregiver_id
        JOIN elderly_profiles ep ON ep.id = ec.elderly_id
        JOIN users eu ON eu.id = ep.user_id
        WHERE c.user_id = ?
          AND ec.role = 'co_caregiver'
          AND ec.status IN ('pending', 'declined', 'removed')
        ORDER BY ec.requested_at DESC, ec.id DESC
        """,
        (caregiver_user_id,),
    ).fetchall()

    return {
        "incoming": [dict(r) for r in incoming_rows],
        "outgoing": [dict(r) for r in outgoing_rows],
    }


def respond_to_join_request(
    conn: sqlite3.Connection,
    *,
    request_id: int,
    responder_user_id: int,
    decision: str,
) -> dict[str, Any]:
    """Primary Caregiver approves or declines a pending co-caregiver request."""
    act = str(decision or "").strip().lower()
    if act not in {"approve", "decline"}:
        return {"ok": False, "status_code": 400, "error": "Decision must be 'approve' or 'decline'."}

    row = conn.execute(
        """
        SELECT ec.*, c.user_id AS requester_uid, c.relationship,
               ep.display_name AS elder_display, eu.login_code,
               ru.full_name AS requester_name
        FROM elder_caregivers ec
        JOIN caregivers c ON c.id = ec.caregiver_id
        JOIN elderly_profiles ep ON ep.id = ec.elderly_id
        JOIN users eu ON eu.id = ep.user_id
        JOIN users ru ON ru.id = c.user_id
        WHERE ec.id = ?
        LIMIT 1
        """,
        (request_id,),
    ).fetchone()
    if row is None:
        return {"ok": False, "status_code": 404, "error": "Join request not found."}

    elderly_id = int(row["elderly_id"])
    if not is_primary_caregiver_for_elder(conn, responder_user_id, elderly_id):
        return {"ok": False, "status_code": 403, "error": "Only the Primary Caregiver can approve or decline access requests."}

    requester_uid = int(row["requester_uid"])
    new_status = "approved" if act == "approve" else "declined"

    if new_status == "approved":
        req_elders = get_caregiver_elders(conn, requester_uid)
        if len(req_elders) >= MAX_ELDERS_PER_CAREGIVER and not any(e["id"] == elderly_id for e in req_elders):
            return {
                "ok": False,
                "status_code": 400,
                "error": f"{row['requester_name']} already manages {MAX_ELDERS_PER_CAREGIVER}/{MAX_ELDERS_PER_CAREGIVER} elders.",
            }

    now = _now_iso()
    try:
        conn.execute("BEGIN")
        conn.execute(
            """
            UPDATE elder_caregivers
            SET status = ?, responded_at = ?, responded_by = ?
            WHERE id = ?
            """,
            (new_status, now, responder_user_id, request_id),
        )
        conn.execute(
            "UPDATE caregivers SET can_approve_meds = ?, updated_at = ? WHERE id = ?",
            (1 if new_status == "approved" else 0, now, int(row["caregiver_id"])),
        )
        # Mark matching request notification read for primary
        conn.execute(
            """
            UPDATE notifications
            SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?)
            WHERE recipient_user_id = ? AND related_table = 'elder_caregivers' AND related_record_id = ? AND is_read = 0
            """,
            (now, responder_user_id, elderly_id),
        )
        notify_caregiver(
            conn,
            recipient_user_id=requester_uid,
            elderly_id=elderly_id if new_status == "approved" else None,
            notification_type="system",
            notif_type=f"co_caregiver_{new_status}",
            title=f"Access {new_status.title()} ({row['login_code']})",
            message=(
                f"You now have live co-caregiver access for {row['elder_display']} ({row['login_code']})."
                if new_status == "approved"
                else f"Your request to join {row['login_code']} was declined by the Primary Caregiver."
            ),
            channel="in_app",
            priority="high" if new_status == "approved" else "normal",
            related_table="elder_caregivers",
            related_record_id=request_id,
            created_at=now,
        )
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=FAMILY_COORD_AGENT_NAME,
            action_type=f"co_caregiver_{new_status}",
            summary=f"[{row['elder_display']}] {row['requester_name']} access request {new_status}.",
            related_table="elder_caregivers",
            related_record_id=request_id,
            metadata={"requester_user_id": requester_uid, "decision": new_status, "requires_approval": 0},
            created_at=now,
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "status_code": 500, "error": f"Database error: {exc}"}

    return {
        "ok": True,
        "status": new_status,
        "message": f"{row['requester_name']} has been {new_status}.",
    }


def get_care_team_for_elder(conn: sqlite3.Connection, elderly_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            ec.id AS membership_id,
            ec.role,
            ec.status,
            ec.requested_at,
            ec.responded_at,
            c.id AS caregiver_id,
            c.relationship,
            c.is_primary,
            c.availability_status,
            u.id AS user_id,
            u.full_name,
            u.email,
            u.phone
        FROM elder_caregivers ec
        JOIN caregivers c ON c.id = ec.caregiver_id
        JOIN users u ON u.id = c.user_id
        WHERE ec.elderly_id = ? AND ec.status = 'approved'
        ORDER BY CASE WHEN ec.role = 'primary' THEN 0 ELSE 1 END, u.full_name ASC
        """,
        (elderly_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def remove_co_caregiver(
    conn: sqlite3.Connection, *, membership_id: int, actor_user_id: int
) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ec.*, c.user_id AS member_uid, u.full_name AS member_name, ep.display_name AS elder_display
        FROM elder_caregivers ec
        JOIN caregivers c ON c.id = ec.caregiver_id
        JOIN users u ON u.id = c.user_id
        JOIN elderly_profiles ep ON ep.id = ec.elderly_id
        WHERE ec.id = ?
        """,
        (membership_id,),
    ).fetchone()
    if row is None:
        return {"ok": False, "status_code": 404, "error": "Member not found."}
    elderly_id = int(row["elderly_id"])
    if not is_primary_caregiver_for_elder(conn, actor_user_id, elderly_id):
        return {"ok": False, "status_code": 403, "error": "Only the Primary Caregiver can remove team members."}
    if row["role"] == "primary":
        return {"ok": False, "status_code": 400, "error": "Cannot remove the Primary Caregiver."}

    now = _now_iso()
    conn.execute("UPDATE elder_caregivers SET status = 'removed', responded_at = ?, responded_by = ? WHERE id = ?", (now, actor_user_id, membership_id))
    conn.execute("UPDATE caregivers SET can_approve_meds = 0, updated_at = ? WHERE id = ?", (now, int(row["caregiver_id"])))
    log_agent_action(
        conn,
        elderly_id=elderly_id,
        agent_name=FAMILY_COORD_AGENT_NAME,
        action_type="co_caregiver_removed",
        summary=f"[{row['elder_display']}] Removed co-caregiver {row['member_name']}.",
        related_table="elder_caregivers",
        related_record_id=membership_id,
        created_at=now,
    )
    conn.commit()
    return {"ok": True, "message": f"Removed {row['member_name']} from the care team."}


def create_handover(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    author_user_id: int,
    author_name: str,
    summary: str,
    next_actions: str | None = None,
    to_caregiver_id: int | None = None,
) -> dict[str, Any]:
    clean_sum = str(summary or "").strip()[:500]
    if len(clean_sum) < 3:
        return {"ok": False, "status_code": 400, "error": "Please write a brief handover summary."}
    clean_next = str(next_actions or "").strip()[:400] or None

    if not caregiver_owns_elder(conn, author_user_id, elderly_id):
        return {"ok": False, "status_code": 403, "error": "Forbidden."}

    from_cg = get_caregiver_row_for_user(conn, author_user_id, elderly_id)
    if from_cg is None:
        return {"ok": False, "status_code": 400, "error": "Caregiver membership missing."}

    now = _now_iso()
    cur = conn.execute(
        """
        INSERT INTO caregiver_handovers (
            elderly_id, from_caregiver_id, to_caregiver_id, summary,
            next_actions, status, handed_over_at, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?)
        """,
        (elderly_id, int(from_cg["id"]), to_caregiver_id, clean_sum, clean_next, now, now, now),
    )
    hid = int(cur.lastrowid)

    # Notify other approved caregivers on this elder's team
    ep = conn.execute("SELECT display_name FROM elderly_profiles WHERE id = ?", (elderly_id,)).fetchone()
    elder_display = ep["display_name"] if ep else "Elder"
    for uid in get_approved_caregiver_user_ids(conn, elderly_id):
        if uid == int(author_user_id):
            continue
        notify_caregiver(
            conn,
            recipient_user_id=uid,
            elderly_id=elderly_id,
            notification_type="system",
            notif_type="shift_handover",
            title=f"[{elder_display}] Shift Handover from {author_name.split()[0]}",
            message=clean_sum[:200],
            channel="in_app",
            priority="normal",
            related_table="caregiver_handovers",
            related_record_id=hid,
            created_at=now,
        )

    log_agent_action(
        conn,
        elderly_id=elderly_id,
        agent_name=FAMILY_COORD_AGENT_NAME,
        action_type="shift_handover_created",
        summary=f"[{elder_display}] {author_name.split()[0]} posted shift handover: {clean_sum[:120]}",
        related_table="caregiver_handovers",
        related_record_id=hid,
        created_at=now,
    )
    conn.commit()
    return {"ok": True, "handover_id": hid, "message": "Shift handover posted to family team."}


def list_handovers_for_elder(conn: sqlite3.Connection, elderly_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            h.id, h.elderly_id, h.summary, h.next_actions, h.status,
            h.handed_over_at, h.acknowledged_at,
            fu.full_name AS from_name, fc.relationship AS from_rel,
            tu.full_name AS to_name, tc.relationship AS to_rel
        FROM caregiver_handovers h
        JOIN caregivers fc ON fc.id = h.from_caregiver_id
        JOIN users fu ON fu.id = fc.user_id
        LEFT JOIN caregivers tc ON tc.id = h.to_caregiver_id
        LEFT JOIN users tu ON tu.id = tc.user_id
        WHERE h.elderly_id = ?
        ORDER BY h.handed_over_at DESC, h.id DESC
        LIMIT 30
        """,
        (elderly_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def update_handover_status(
    conn: sqlite3.Connection, *, handover_id: int, actor_user_id: int, new_status: str
) -> dict[str, Any]:
    if new_status not in {"acknowledged", "completed"}:
        return {"ok": False, "status_code": 400, "error": "Invalid handover status."}
    row = conn.execute("SELECT * FROM caregiver_handovers WHERE id = ?", (handover_id,)).fetchone()
    if row is None:
        return {"ok": False, "status_code": 404, "error": "Handover not found."}
    if not caregiver_owns_elder(conn, actor_user_id, int(row["elderly_id"])):
        return {"ok": False, "status_code": 403, "error": "Forbidden."}

    now = _now_iso()
    conn.execute(
        """
        UPDATE caregiver_handovers
        SET status = ?, acknowledged_at = COALESCE(acknowledged_at, ?), updated_at = ?
        WHERE id = ?
        """,
        (new_status, now, now, handover_id),
    )
    conn.commit()
    return {"ok": True, "status": new_status, "message": f"Handover marked {new_status}."}
