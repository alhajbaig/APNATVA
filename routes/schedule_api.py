"""Schedule REST API Blueprint — Daily Tasks, Doctor Appointments & Draft Approvals."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from typing import Any

from flask import Blueprint, jsonify, request, session

from agents.reminder_escalation_agent import close_reminder_for_item
from agents.routine_agent import ROUTINE_AGENT_NAME
from database.db import get_db
from services.audit_logger import log_agent_action
from services.notifier import notify_elder
from services.auth_helpers import (
    caregiver_owns_elder,
    get_authorized_elder_id,
    get_caregiver_row_for_user,
    get_elder_by_id,
    login_required,
    role_required,
)

schedule_api_bp = Blueprint("schedule_api", __name__)
TIME_24H_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
VALID_APPT_STATUSES = frozenset({"draft", "scheduled", "confirmed", "completed", "cancelled", "rescheduled"})


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _normalize_due_iso(raw_dt: str | None, fallback_time: str = "09:00") -> str:
    raw = (raw_dt or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", raw):
        return f"{raw[:16]}:00"
    today = datetime.now().strftime("%Y-%m-%d")
    if TIME_24H_RE.match(raw):
        return f"{today}T{raw}:00"
    return f"{today}T{fallback_time}:00"


def _fmt_due_label(iso_dt: str | None) -> str:
    raw = str(iso_dt or "").strip()
    if not raw:
        return "today"
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%I:%M %p")
    except ValueError:
        return raw


@schedule_api_bp.get("/api/schedule")
@login_required
@role_required("elderly", "caregiver")
def api_get_schedule():
    """Return tasks & appointments strictly scoped by family elderly_id.

    Elderly users NEVER see unapproved 'draft' items.
    """
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": True, "tasks": [], "appointments": [], "drafts": [], "counts": {"pending_tasks": 0, "upcoming_appointments": 0, "drafts": 0}}), 200

    is_caregiver = session.get("role") == "caregiver"

    task_query = """
        SELECT id, elderly_id, title, description, category, priority, due_at, status, completed_at
        FROM tasks
        WHERE elderly_id = ?
    """
    appt_query = """
        SELECT id, elderly_id, doctor_name, specialty, clinic_name, appointment_at, notes, status
        FROM appointments
        WHERE elderly_id = ?
    """
    if not is_caregiver:
        task_query += " AND status != 'draft' AND status != 'cancelled'"
        appt_query += " AND status != 'draft' AND status != 'cancelled'"

    task_query += " ORDER BY due_at ASC, id ASC"
    appt_query += " ORDER BY appointment_at ASC, id ASC"

    tasks = [dict(r) for r in conn.execute(task_query, (eid,)).fetchall()]
    appointments = [dict(r) for r in conn.execute(appt_query, (eid,)).fetchall()]

    drafts: list[dict[str, Any]] = []
    if is_caregiver:
        for t in tasks:
            if t["status"] == "draft":
                drafts.append({"kind": "task", "id": t["id"], "title": t["title"], "when": t["due_at"], "notes": t["description"]})
        for a in appointments:
            if a["status"] == "draft":
                drafts.append({"kind": "appointment", "id": a["id"], "title": a["doctor_name"], "when": a["appointment_at"], "notes": a["notes"]})

    pending_tasks = sum(1 for t in tasks if t["status"] in ("pending", "in_progress"))
    upcoming_appts = sum(1 for a in appointments if a["status"] in ("scheduled", "confirmed", "rescheduled"))

    return (
        jsonify(
            {
                "ok": True,
                "elderly_id": eid,
                "tasks": tasks,
                "appointments": appointments,
                "drafts": drafts,
                "counts": {
                    "pending_tasks": pending_tasks,
                    "upcoming_appointments": upcoming_appts,
                    "drafts": len(drafts),
                },
                "timestamp": _now_iso(),
            }
        ),
        200,
    )


@schedule_api_bp.post("/api/tasks")
@login_required
@role_required("caregiver")
def api_create_task():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please select or register an elder first."}), 400

    title = str(payload.get("title") or "").strip()
    if len(title) < 2:
        return jsonify({"ok": False, "error": "Task title is required."}), 400
    notes = str(payload.get("description") or payload.get("notes") or "").strip() or None
    due_at = _normalize_due_iso(payload.get("due_at") or payload.get("scheduled_time"), "09:00")
    status = "draft" if str(payload.get("status") or "").lower() == "draft" else "pending"
    elder = get_elder_by_id(conn, eid)
    cg_row = get_caregiver_row_for_user(conn, int(session["user_id"]), eid)
    now = _now_iso()

    cur = conn.execute(
        """
        INSERT INTO tasks (elderly_id, assigned_caregiver_id, title, description, category, priority, due_at, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'routine', 'normal', ?, ?, ?, ?)
        """,
        (eid, int(cg_row["id"]) if cg_row else None, title, notes, due_at, status, now, now),
    )
    tid = int(cur.lastrowid)
    log_agent_action(
        conn, elderly_id=eid, agent_name=ROUTINE_AGENT_NAME, action_type="task_added",
        summary=f"[{elder['display_name']}] Added task: {title}.",
        related_table="tasks", related_record_id=tid,
        metadata={"elder_name": elder["display_name"], "title": title},
    )
    if status != "draft":
        cg_first = (session.get("name") or "Your caregiver").split()[0]
        due_label = _fmt_due_label(due_at)
        notify_elder(
            conn,
            elderly_id=eid,
            notif_type="task_assigned",
            title=f"New task: {title}",
            message=f"New task from {cg_first}: {title} at {due_label}",
            related_table="tasks",
            related_record_id=tid,
            created_at=now,
        )
    conn.commit()
    row = dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone())
    return jsonify({"ok": True, "message": f"Task '{title}' added.", "task": row}), 201


@schedule_api_bp.patch("/api/tasks/<int:task_id>")
@login_required
@role_required("caregiver")
def api_edit_task(task_id: int):
    conn = get_db()
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    eid = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden."}), 403

    payload = request.get_json(silent=True) or {}
    title = str(payload.get("title") or row["title"]).strip()
    notes = str(payload.get("description") if "description" in payload else (row["description"] or "")).strip() or None
    due_at = _normalize_due_iso(payload.get("due_at"), "09:00") if payload.get("due_at") else row["due_at"]
    conn.execute(
        "UPDATE tasks SET title = ?, description = ?, due_at = ?, updated_at = ? WHERE id = ?",
        (title, notes, due_at, _now_iso(), task_id),
    )
    conn.commit()
    return jsonify({"ok": True, "message": "Task updated.", "task": dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())}), 200


@schedule_api_bp.post("/api/tasks/<int:task_id>/toggle")
@login_required
@role_required("elderly", "caregiver")
def api_toggle_task(task_id: int):
    conn = get_db()
    row = conn.execute(
        """
        SELECT t.*, ep.user_id AS elderly_user_id, ep.display_name AS elder_display
        FROM tasks t JOIN elderly_profiles ep ON ep.id = t.elderly_id
        WHERE t.id = ?
        """,
        (task_id,),
    ).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Task not found."}), 404

    eid = int(row["elderly_id"])
    if session.get("role") == "elderly":
        if int(row["elderly_user_id"]) != int(session["user_id"]):
            return jsonify({"ok": False, "error": "Forbidden."}), 403
        if row["status"] == "draft":
            return jsonify({"ok": False, "error": "Task is awaiting caregiver approval."}), 400
    elif not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden."}), 403

    new_status = "pending" if row["status"] == "completed" else "completed"
    now = _now_iso()
    completed_at = now if new_status == "completed" else None

    conn.execute(
        "UPDATE tasks SET status = ?, completed_at = ?, updated_at = ? WHERE id = ?",
        (new_status, completed_at, now, task_id),
    )
    log_agent_action(
        conn, elderly_id=eid, agent_name=ROUTINE_AGENT_NAME,
        action_type="task_completed" if new_status == "completed" else "task_reopened",
        summary=f"[{row['elder_display']}] {session.get('name', 'User')} marked '{row['title']}' as {new_status}.",
        related_table="tasks", related_record_id=task_id,
        metadata={"elder_name": row["elder_display"], "status": new_status},
    )
    if new_status == "completed":
        close_reminder_for_item(conn, "task", task_id, "confirmed")
    conn.commit()
    return jsonify({"ok": True, "message": f"Task marked {new_status}.", "task": dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())}), 200


@schedule_api_bp.patch("/api/tasks/<int:task_id>/approve")
@login_required
@role_required("caregiver")
def api_approve_task(task_id: int):
    conn = get_db()
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    eid = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden."}), 403
    elder = get_elder_by_id(conn, eid)
    conn.execute("UPDATE tasks SET status = 'pending', updated_at = ? WHERE id = ?", (_now_iso(), task_id))
    log_agent_action(
        conn, elderly_id=eid, agent_name=ROUTINE_AGENT_NAME, action_type="task_approved",
        summary=f"[{elder['display_name']}] Approved draft task: {row['title']}.",
        related_table="tasks", related_record_id=task_id,
        metadata={"elder_name": elder["display_name"]},
    )
    notify_elder(
        conn,
        elderly_id=eid,
        notif_type="draft_approved",
        title=f"Task confirmed: {row['title']}",
        message=f"Confirmed: {row['title']} at {_fmt_due_label(row['due_at'])}",
        related_table="tasks",
        related_record_id=task_id,
    )
    conn.commit()
    return jsonify({"ok": True, "message": f"Draft task '{row['title']}' approved!"}), 200


@schedule_api_bp.delete("/api/tasks/<int:task_id>")
@login_required
@role_required("caregiver")
def api_delete_task(task_id: int):
    conn = get_db()
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    eid = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden."}), 403
    conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    conn.commit()
    return jsonify({"ok": True, "message": f"Task '{row['title']}' deleted.", "deleted_id": task_id}), 200


@schedule_api_bp.post("/api/appointments")
@login_required
@role_required("caregiver")
def api_create_appointment():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please select or register an elder first."}), 400

    doctor_name = str(payload.get("doctor_name") or "").strip()
    if len(doctor_name) < 2:
        return jsonify({"ok": False, "error": "Doctor name is required."}), 400
    specialty = str(payload.get("specialty") or "General Consultation").strip()
    clinic = str(payload.get("clinic_name") or "").strip() or None
    notes = str(payload.get("notes") or "").strip() or None
    appt_at = _normalize_due_iso(payload.get("appointment_at"), "10:00")
    status = "draft" if str(payload.get("status") or "").lower() == "draft" else "scheduled"
    elder = get_elder_by_id(conn, eid)
    cg_row = get_caregiver_row_for_user(conn, int(session["user_id"]), eid)
    now = _now_iso()

    cur = conn.execute(
        """
        INSERT INTO appointments (elderly_id, caregiver_id, doctor_name, specialty, clinic_name, appointment_at, notes, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (eid, int(cg_row["id"]) if cg_row else None, doctor_name, specialty, clinic, appt_at, notes, status, now, now),
    )
    aid = int(cur.lastrowid)
    log_agent_action(
        conn, elderly_id=eid, agent_name=ROUTINE_AGENT_NAME, action_type="appointment_added",
        summary=f"[{elder['display_name']}] Scheduled {doctor_name} ({specialty}).",
        related_table="appointments", related_record_id=aid,
        metadata={"elder_name": elder["display_name"], "doctor_name": doctor_name},
    )
    if status != "draft":
        notify_elder(
            conn,
            elderly_id=eid,
            notif_type="draft_approved",
            title=f"Visit scheduled: {doctor_name}",
            message=f"Confirmed: {doctor_name} at {_fmt_due_label(appt_at)}",
            related_table="appointments",
            related_record_id=aid,
            created_at=now,
        )
    conn.commit()
    return jsonify({"ok": True, "message": f"Appointment with {doctor_name} saved.", "appointment": dict(conn.execute("SELECT * FROM appointments WHERE id = ?", (aid,)).fetchone())}), 201


@schedule_api_bp.patch("/api/appointments/<int:appt_id>/approve")
@login_required
@role_required("caregiver")
def api_approve_appointment(appt_id: int):
    conn = get_db()
    row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Appointment not found."}), 404
    eid = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden."}), 403
    elder = get_elder_by_id(conn, eid)
    conn.execute("UPDATE appointments SET status = 'scheduled', updated_at = ? WHERE id = ?", (_now_iso(), appt_id))
    log_agent_action(
        conn, elderly_id=eid, agent_name=ROUTINE_AGENT_NAME, action_type="appointment_approved",
        summary=f"[{elder['display_name']}] Approved draft appointment: {row['doctor_name']}.",
        related_table="appointments", related_record_id=appt_id,
        metadata={"elder_name": elder["display_name"], "doctor_name": row["doctor_name"]},
    )
    notify_elder(
        conn,
        elderly_id=eid,
        notif_type="draft_approved",
        title=f"Appointment confirmed: {row['doctor_name']}",
        message=f"Confirmed: {row['doctor_name']} at {_fmt_due_label(row['appointment_at'])}",
        related_table="appointments",
        related_record_id=appt_id,
    )
    conn.commit()
    return jsonify({"ok": True, "message": f"Appointment with {row['doctor_name']} approved!"}), 200


@schedule_api_bp.patch("/api/appointments/<int:appt_id>/status")
@login_required
@role_required("caregiver")
def api_update_appointment_status(appt_id: int):
    conn = get_db()
    row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Appointment not found."}), 404
    eid = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden."}), 403
    payload = request.get_json(silent=True) or {}
    new_status = str(payload.get("status") or "").strip().lower()
    if new_status not in VALID_APPT_STATUSES:
        return jsonify({"ok": False, "error": "Invalid appointment status."}), 400
    conn.execute("UPDATE appointments SET status = ?, updated_at = ? WHERE id = ?", (new_status, _now_iso(), appt_id))
    conn.commit()
    return jsonify({"ok": True, "message": f"Appointment marked {new_status}."}), 200


@schedule_api_bp.delete("/api/appointments/<int:appt_id>")
@login_required
@role_required("caregiver")
def api_delete_appointment(appt_id: int):
    conn = get_db()
    row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Appointment not found."}), 404
    eid = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden."}), 403
    conn.execute("DELETE FROM appointments WHERE id = ?", (appt_id,))
    conn.commit()
    return jsonify({"ok": True, "message": f"Appointment with {row['doctor_name']} removed.", "deleted_id": appt_id}), 200
