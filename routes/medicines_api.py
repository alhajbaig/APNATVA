"""Medicines REST API Blueprint — CRUD, approval toggle, confirm, skip, undo."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from typing import Any

from flask import Blueprint, jsonify, request, session

from agents import medication_agent
from database.db import get_db
from services.audit_logger import log_agent_action
from services.notifier import notify_elder
from services.auth_helpers import (
    caregiver_owns_elder,
    get_authorized_elder_id,
    get_caregiver_row_for_user,
    get_elder_by_id,
    get_primary_caregiver,
    login_required,
    role_required,
)

medicines_api_bp = Blueprint("medicines_api", __name__)

TIME_24H_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
VALID_MED_STATUSES = frozenset({"confirmed", "skipped", "unconfirmed"})
VALID_APPROVAL_STATUSES = frozenset({"approved", "pending"})


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _format_time_label(time_24h: str) -> str:
    return datetime.strptime(time_24h, "%H:%M").strftime("%I:%M %p")


def serialize_medicine(row: sqlite3.Row) -> dict[str, Any]:
    approved_full = row["approved_by_name"] or "Primary Caregiver"
    return {
        "id": int(row["id"]),
        "elderly_id": int(row["elderly_id"]),
        "medication_name": row["medication_name"],
        "dosage": row["dosage"],
        "purpose": row["purpose"] or "Daily Care",
        "scheduled_time": row["scheduled_time"],
        "scheduled_time_label": row["scheduled_time_label"],
        "frequency": row["frequency"],
        "instructions": row["instructions"],
        "instructions_hi": row["instructions_hi"] or row["instructions"],
        "instructions_hinglish": row["instructions_hinglish"] or row["instructions"],
        "approval_status": row["approval_status"],
        "is_active": bool(row["is_active"]),
        "last_taken_status": row["last_taken_status"],
        "last_taken_at": row["last_taken_at"],
        "last_note": row["last_note"],
        "approved_by_name": approved_full,
        "approved_by_first_name": approved_full.split()[0],
        "approved_by_relationship": row["approved_by_relationship"] or "Caregiver",
        "approved_by_is_primary": bool(row["approved_by_is_primary"]),
        "stock_count": row["stock_count"] if "stock_count" in row.keys() else None,
        "low_stock_threshold": row["low_stock_threshold"] if "low_stock_threshold" in row.keys() and row["low_stock_threshold"] is not None else 3,
        "refill_alerted": bool(row["refill_alerted"]) if "refill_alerted" in row.keys() and row["refill_alerted"] else False,
        "last_refill_at": row["last_refill_at"] if "last_refill_at" in row.keys() else None,
        "updated_at": row["updated_at"],
    }


def fetch_medicines_and_summary(
    conn: sqlite3.Connection, elderly_id: int, *, include_pending: bool = False
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    query = """
        SELECT
            m.*,
            cu.full_name AS approved_by_name,
            c.relationship AS approved_by_relationship,
            COALESCE(c.is_primary, 0) AS approved_by_is_primary
        FROM medication_schedules m
        LEFT JOIN caregivers c ON c.id = m.approved_by_caregiver_id
        LEFT JOIN users cu ON cu.id = c.user_id
        WHERE m.elderly_id = ? AND m.is_active = 1
    """
    if not include_pending:
        query += " AND m.approval_status = 'approved'"
    query += " ORDER BY m.scheduled_time ASC, m.id ASC"

    rows = conn.execute(query, (elderly_id,)).fetchall()
    medicines = [serialize_medicine(row) for row in rows]
    approved = [m for m in medicines if m["approval_status"] == "approved"]
    total = len(approved)
    confirmed = sum(1 for m in approved if m["last_taken_status"] == "confirmed")
    skipped = sum(1 for m in approved if m["last_taken_status"] == "skipped")
    unconfirmed = sum(1 for m in approved if m["last_taken_status"] == "unconfirmed")
    pending_approval = sum(1 for m in medicines if m["approval_status"] == "pending")
    pct = round((confirmed / total) * 100) if total > 0 else 0

    return medicines, {
        "total": total,
        "all_count": len(medicines),
        "pending_approval": pending_approval,
        "confirmed": confirmed,
        "skipped": skipped,
        "unconfirmed": unconfirmed,
        "progress_percent": pct,
        "adherence_percent": pct,
    }


@medicines_api_bp.get("/api/medicines")
@login_required
@role_required("elderly", "caregiver")
def api_get_medicines():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return (
            jsonify(
                {
                    "ok": True,
                    "elderly": None,
                    "primary_caregiver": None,
                    "medicines": [],
                    "summary": {
                        "total": 0, "all_count": 0, "pending_approval": 0,
                        "confirmed": 0, "skipped": 0, "unconfirmed": 0,
                        "progress_percent": 0, "adherence_percent": 0,
                    },
                    "timestamp": _now_iso(),
                }
            ),
            200,
        )

    wants_all = str(request.args.get("all", "")).lower() in {"1", "true", "yes"}
    include_pending = wants_all and session.get("role") == "caregiver"
    medicines, summary = fetch_medicines_and_summary(conn, eid, include_pending=include_pending)
    return (
        jsonify(
            {
                "ok": True,
                "elderly": get_elder_by_id(conn, eid),
                "primary_caregiver": get_primary_caregiver(conn, eid),
                "medicines": medicines,
                "summary": summary,
                "timestamp": _now_iso(),
            }
        ),
        200,
    )


@medicines_api_bp.post("/api/medicines")
@login_required
@role_required("caregiver")
def api_create_medicine():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Request body must be valid JSON."}), 400

    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please register an elder first."}), 400

    medication_name = str(payload.get("medication_name") or "").strip()
    dosage = str(payload.get("dosage") or "1 tablet").strip()
    purpose = str(payload.get("purpose") or "Daily Care").strip()
    scheduled_time = str(payload.get("scheduled_time") or "").strip()
    instructions = str(payload.get("instructions") or "").strip()
    approval_status = str(payload.get("approval_status") or "pending").strip().lower()

    if len(medication_name) < 2:
        return jsonify({"ok": False, "error": "Medicine name is required."}), 400
    if not TIME_24H_RE.match(scheduled_time):
        return jsonify({"ok": False, "error": "scheduled_time must be HH:MM 24-hour format."}), 400
    if not instructions:
        return jsonify({"ok": False, "error": "Instructions are required."}), 400
    if approval_status not in VALID_APPROVAL_STATUSES:
        return jsonify({"ok": False, "error": "approval_status must be 'approved' or 'pending'."}), 400

    elder = get_elder_by_id(conn, eid)
    cg_row = get_caregiver_row_for_user(conn, int(session["user_id"]), eid)
    time_label = _format_time_label(scheduled_time)
    now = _now_iso()

    try:
        conn.execute("BEGIN")
        cur = conn.execute(
            """
            INSERT INTO medication_schedules (
                elderly_id, approved_by_caregiver_id, medication_name, dosage,
                purpose, scheduled_time, scheduled_time_label, frequency,
                instructions, instructions_hi, instructions_hinglish,
                approval_status, is_active, last_taken_status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Daily', ?, ?, ?, ?, 1, 'unconfirmed', ?, ?)
            """,
            (
                eid,
                int(cg_row["id"]) if cg_row else None,
                medication_name, dosage, purpose, scheduled_time, time_label,
                instructions, instructions, instructions, approval_status, now, now,
            ),
        )
        med_id = int(cur.lastrowid)
        log_agent_action(
            conn,
            elderly_id=eid,
            agent_name=medication_agent.MED_AGENT_NAME,
            action_type="medicine_added",
            summary=f"[{elder['display_name']}] {session.get('name', 'Caregiver')} added {medication_name} ({time_label}) as {approval_status}.",
            related_record_id=med_id,
            metadata={"elder_name": elder["display_name"], "medication_name": medication_name, "approval_status": approval_status},
        )
        if approval_status == "approved":
            notify_elder(
                conn,
                elderly_id=eid,
                notif_type="medicine_added",
                title=f"New medicine: {medication_name}",
                message=f"New medicine added: {medication_name} ({dosage}) at {time_label}",
                related_table="medication_schedules",
                related_record_id=med_id,
                created_at=now,
            )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return jsonify({"ok": False, "error": f"{medication_name} is already scheduled for {time_label}."}), 409
    except sqlite3.Error as exc:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Database error: {exc}"}), 500

    row = conn.execute(
        """
        SELECT m.*, cu.full_name AS approved_by_name, c.relationship AS approved_by_relationship,
               COALESCE(c.is_primary, 0) AS approved_by_is_primary
        FROM medication_schedules m
        LEFT JOIN caregivers c ON c.id = m.approved_by_caregiver_id
        LEFT JOIN users cu ON cu.id = c.user_id
        WHERE m.id = ?
        """,
        (med_id,),
    ).fetchone()
    _, summary = fetch_medicines_and_summary(conn, eid, include_pending=True)
    return jsonify({"ok": True, "message": f"{medication_name} added for {elder['display_name']}.", "medicine": serialize_medicine(row), "summary": summary}), 201


@medicines_api_bp.patch("/api/medicines/<int:med_id>/approve")
@login_required
@role_required("caregiver")
def api_toggle_medicine_approval(med_id: int):
    conn = get_db()
    med_row = conn.execute("SELECT * FROM medication_schedules WHERE id = ? AND is_active = 1", (med_id,)).fetchone()
    if med_row is None:
        return jsonify({"ok": False, "error": "Medicine not found."}), 404

    elderly_id = int(med_row["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), elderly_id):
        return jsonify({"ok": False, "error": "Forbidden: medicine belongs to another account."}), 403

    payload = request.get_json(silent=True) or {}
    requested = payload.get("approval_status")
    new_status = (
        str(requested).strip().lower()
        if requested is not None
        else ("pending" if med_row["approval_status"] == "approved" else "approved")
    )
    if new_status not in VALID_APPROVAL_STATUSES:
        return jsonify({"ok": False, "error": "approval_status must be 'approved' or 'pending'."}), 400

    elder = get_elder_by_id(conn, elderly_id)
    cg_row = get_caregiver_row_for_user(conn, int(session["user_id"]), elderly_id)
    try:
        conn.execute("BEGIN")
        conn.execute(
            "UPDATE medication_schedules SET approval_status = ?, approved_by_caregiver_id = ?, updated_at = ? WHERE id = ?",
            (new_status, int(cg_row["id"]) if cg_row else med_row["approved_by_caregiver_id"], _now_iso(), med_id),
        )
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=medication_agent.MED_AGENT_NAME,
            action_type=f"medicine_{new_status}",
            summary=f"[{elder['display_name']}] {med_row['medication_name']} marked as {new_status}.",
            related_record_id=med_id,
            metadata={"elder_name": elder["display_name"], "new_approval": new_status},
        )
        if new_status == "approved" and med_row["approval_status"] != "approved":
            notify_elder(
                conn,
                elderly_id=elderly_id,
                notif_type="medicine_added",
                title=f"Medicine approved: {med_row['medication_name']}",
                message=f"New medicine added: {med_row['medication_name']} ({med_row['dosage']}) at {med_row['scheduled_time_label']}",
                related_table="medication_schedules",
                related_record_id=med_id,
            )
        elif new_status == "pending" and med_row["approval_status"] == "approved":
            notify_elder(
                conn,
                elderly_id=elderly_id,
                notif_type="medicine_updated",
                title=f"Medicine paused: {med_row['medication_name']}",
                message=f"{med_row['medication_name']} has been moved back to pending review by your caregiver.",
                related_table="medication_schedules",
                related_record_id=med_id,
            )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Database error: {exc}"}), 500

    updated = conn.execute(
        """
        SELECT m.*, cu.full_name AS approved_by_name, c.relationship AS approved_by_relationship,
               COALESCE(c.is_primary, 0) AS approved_by_is_primary
        FROM medication_schedules m
        LEFT JOIN caregivers c ON c.id = m.approved_by_caregiver_id
        LEFT JOIN users cu ON cu.id = c.user_id
        WHERE m.id = ?
        """,
        (med_id,),
    ).fetchone()
    _, summary = fetch_medicines_and_summary(conn, elderly_id, include_pending=True)
    return jsonify({"ok": True, "message": f"{med_row['medication_name']} is now {new_status}.", "medicine": serialize_medicine(updated), "summary": summary}), 200


@medicines_api_bp.delete("/api/medicines/<int:med_id>")
@login_required
@role_required("caregiver")
def api_delete_medicine(med_id: int):
    conn = get_db()
    med_row = conn.execute("SELECT * FROM medication_schedules WHERE id = ? AND is_active = 1", (med_id,)).fetchone()
    if med_row is None:
        return jsonify({"ok": False, "error": "Medicine not found."}), 404

    elderly_id = int(med_row["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), elderly_id):
        return jsonify({"ok": False, "error": "Forbidden: medicine belongs to another account."}), 403

    elder = get_elder_by_id(conn, elderly_id)
    try:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM medication_schedules WHERE id = ?", (med_id,))
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=medication_agent.MED_AGENT_NAME,
            action_type="medicine_deleted",
            summary=f"[{elder['display_name']}] Removed {med_row['medication_name']} ({med_row['scheduled_time_label']}).",
            related_record_id=med_id,
            metadata={"elder_name": elder["display_name"], "medication_name": med_row["medication_name"]},
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Database error: {exc}"}), 500

    _, summary = fetch_medicines_and_summary(conn, elderly_id, include_pending=True)
    return jsonify({"ok": True, "message": f"{med_row['medication_name']} removed.", "deleted_id": med_id, "summary": summary}), 200


@medicines_api_bp.post("/api/medicines/<int:med_id>/respond")
@login_required
@role_required("elderly", "caregiver")
def api_respond_medicine(med_id: int):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Request body must be valid JSON."}), 400

    raw_status = payload.get("status")
    if not isinstance(raw_status, str) or raw_status.strip().lower() not in VALID_MED_STATUSES:
        return jsonify({"ok": False, "error": "Field 'status' must be confirmed, skipped, or unconfirmed."}), 400
    status = raw_status.strip().lower()
    raw_note = payload.get("note")
    note = raw_note.strip()[:300] if isinstance(raw_note, str) and raw_note.strip() else None

    conn = get_db()
    med_row = conn.execute(
        """
        SELECT m.id, m.elderly_id, m.medication_name, m.approval_status, ep.user_id AS elderly_user_id
        FROM medication_schedules m
        JOIN elderly_profiles ep ON ep.id = m.elderly_id
        WHERE m.id = ? AND m.is_active = 1
        """,
        (med_id,),
    ).fetchone()
    if med_row is None:
        return jsonify({"ok": False, "error": "Medicine not found."}), 404

    elderly_id = int(med_row["elderly_id"])
    if session.get("role") == "elderly":
        if int(med_row["elderly_user_id"]) != int(session["user_id"]):
            return jsonify({"ok": False, "error": "Forbidden for this resident."}), 403
        if med_row["approval_status"] != "approved":
            return jsonify({"ok": False, "error": "Medicine is awaiting caregiver approval."}), 400
    elif not caregiver_owns_elder(conn, int(session["user_id"]), elderly_id):
        return jsonify({"ok": False, "error": "Forbidden: medicine belongs to another account."}), 403

    res = medication_agent.record_response(
        conn,
        med_id,
        status,
        elderly_id=elderly_id,
        actor_name=session.get("name", "User"),
        note=note,
        source="tap",
    )
    if not res.get("ok"):
        return jsonify(res), 400

    updated = conn.execute(
        """
        SELECT m.*, cu.full_name AS approved_by_name, c.relationship AS approved_by_relationship,
               COALESCE(c.is_primary, 0) AS approved_by_is_primary
        FROM medication_schedules m
        LEFT JOIN caregivers c ON c.id = m.approved_by_caregiver_id
        LEFT JOIN users cu ON cu.id = c.user_id
        WHERE m.id = ?
        """,
        (med_id,),
    ).fetchone()
    include_pending = session.get("role") == "caregiver"
    _, summary = fetch_medicines_and_summary(conn, elderly_id, include_pending=include_pending)
    cg_first = res["primary_caregiver_first"]
    med_name = med_row["medication_name"]

    msg = (
        f"Saved! {med_name} marked as taken."
        if status == "confirmed"
        else (f"Saved! {cg_first} has been notified." if status == "skipped" else f"{med_name} moved back to pending.")
    )
    return (
        jsonify(
            {
                "ok": True,
                "message": msg,
                "medicine": serialize_medicine(updated),
                "summary": summary,
                "notification_sent": res["notification_sent"],
                "primary_caregiver_name": cg_first,
                "timestamp": _now_iso(),
            }
        ),
        200,
    )
