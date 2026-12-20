"""Two-Way Live Notifications REST API Blueprint (Caregiver <-> Elder).

Endpoints:
- GET  /api/elder/notifications           (elderly)   -> unread count + latest 15
- POST /api/elder/notifications/<id>/read (elderly)   -> mark single read (ownership check)
- POST /api/elder/notifications/read-all  (elderly)   -> mark all elder notifications read
- POST /api/caregiver/send-note           (caregiver) -> send short warm note to active elder
"""

from __future__ import annotations

from datetime import datetime

from flask import Blueprint, jsonify, request, session

from database.db import get_db
from services.audit_logger import log_agent_action
from services.auth_helpers import (
    get_authorized_elder_id,
    get_elder_by_id,
    get_elderly_for_current_user,
    get_primary_caregiver,
    login_required,
    role_required,
)
from services.notifier import notify_elder

notifications_api_bp = Blueprint("notifications_api", __name__)
MAX_NOTE_LEN = 240


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@notifications_api_bp.get("/api/elder/notifications")
@login_required
@role_required("elderly")
def api_elder_notifications():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": True, "notifications": [], "unread_count": 0, "caregiver_name": "Caregiver"}), 200

    eid = int(elderly["id"])
    cg = get_primary_caregiver(conn, eid)
    cg_first = cg["full_name"].split()[0] if cg and cg.get("full_name") else "Caregiver"

    rows = conn.execute(
        """
        SELECT id, elderly_id, notification_type, notif_type, title, message,
               priority, is_read, related_table, related_record_id, created_at, read_at
        FROM notifications
        WHERE elderly_id = ?
          AND recipient_role = 'elderly'
        ORDER BY id DESC
        LIMIT 15
        """,
        (eid,),
    ).fetchall()

    unread_row = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM notifications
        WHERE elderly_id = ? AND recipient_role = 'elderly' AND is_read = 0
        """,
        (eid,),
    ).fetchone()

    sos_active = (
        conn.execute(
            "SELECT 1 FROM emergency_alerts WHERE elderly_id = ? AND status IN ('active', 'acknowledged') LIMIT 1",
            (eid,),
        ).fetchone()
        is not None
    )

    items = [
        {
            "id": int(r["id"]),
            "elderly_id": int(r["elderly_id"]),
            "notif_type": r["notif_type"] or r["notification_type"] or "general",
            "title": r["title"],
            "message": r["message"],
            "priority": r["priority"] or "normal",
            "is_read": bool(r["is_read"]),
            "related_table": r["related_table"],
            "related_record_id": r["related_record_id"],
            "created_at": r["created_at"],
            "read_at": r["read_at"],
        }
        for r in rows
    ]

    return (
        jsonify(
            {
                "ok": True,
                "notifications": items,
                "unread_count": int(unread_row["cnt"] or 0),
                "caregiver_name": cg_first,
                "emergency_active": sos_active,
            }
        ),
        200,
    )


@notifications_api_bp.post("/api/elder/notifications/<int:notif_id>/read")
@login_required
@role_required("elderly")
def api_elder_mark_read(notif_id: int):
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": False, "error": "No elderly profile found."}), 404

    row = conn.execute(
        "SELECT id, elderly_id, recipient_role FROM notifications WHERE id = ?",
        (notif_id,),
    ).fetchone()
    if row is None or row["recipient_role"] != "elderly":
        return jsonify({"ok": False, "error": "Notification not found."}), 404
    if int(row["elderly_id"]) != int(elderly["id"]):
        return jsonify({"ok": False, "error": "Forbidden: notification belongs to another resident."}), 403

    now = _now_iso()
    conn.execute(
        "UPDATE notifications SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?) WHERE id = ?",
        (now, notif_id),
    )
    conn.commit()
    return jsonify({"ok": True, "notification_id": notif_id, "read_at": now}), 200


@notifications_api_bp.post("/api/elder/notifications/read-all")
@login_required
@role_required("elderly")
def api_elder_mark_all_read():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": False, "error": "No elderly profile found."}), 404

    now = _now_iso()
    cur = conn.execute(
        """
        UPDATE notifications
        SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?)
        WHERE elderly_id = ? AND recipient_role = 'elderly' AND is_read = 0
        """,
        (now, int(elderly["id"])),
    )
    conn.commit()
    return jsonify({"ok": True, "marked_count": cur.rowcount}), 200


@notifications_api_bp.post("/api/caregiver/send-note")
@login_required
@role_required("caregiver")
def api_caregiver_send_note():
    payload = request.get_json(silent=True) or {}
    raw_msg = str(payload.get("message") or "").strip()
    if not raw_msg:
        return jsonify({"ok": False, "error": "Please enter a short message first."}), 400
    if len(raw_msg) > MAX_NOTE_LEN:
        return jsonify({"ok": False, "error": f"Message must be {MAX_NOTE_LEN} characters or less."}), 400

    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please register or select an elder first."}), 400

    elder = get_elder_by_id(conn, eid)
    cg_first = (session.get("name") or "Your caregiver").split()[0]
    now = _now_iso()

    notif_id = notify_elder(
        conn,
        elderly_id=eid,
        notif_type="caregiver_note",
        title=f"Message from {cg_first}",
        message=raw_msg,
        channel="in_app",
        priority="normal",
        related_table="elderly_profiles",
        related_record_id=eid,
        created_at=now,
    )
    log_agent_action(
        conn,
        elderly_id=eid,
        agent_name="Family Coordination Agent",
        action_type="caregiver_note_sent",
        summary=f"[{elder['display_name']}] {cg_first} sent update: \"{raw_msg}\"",
        related_table="notifications",
        related_record_id=notif_id,
        metadata={"elder_name": elder["display_name"], "notif_type": "caregiver_note", "requires_approval": 0},
        created_at=now,
    )
    conn.commit()
    return (
        jsonify(
            {
                "ok": True,
                "notification_id": notif_id,
                "message": f"Update sent to {elder['display_name']}.",
            }
        ),
        201,
    )
