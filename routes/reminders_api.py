"""Reminders & Missed-Dose Escalation REST API Blueprint (Phase 5 — Deterministic)."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, session

from agents import reminder_escalation_agent as rea
from database.db import get_db
from services.auth_helpers import (
    caregiver_owns_elder,
    get_authorized_elder_id,
    get_elderly_for_current_user,
    login_required,
    role_required,
)

reminders_api_bp = Blueprint("reminders_api", __name__)


@reminders_api_bp.get("/api/reminders/elder-active")
@login_required
@role_required("elderly")
def api_reminders_elder_active():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": True, "reminders": [], "emergency_active": False}), 200

    # Safe on-demand check when scheduler is paused/just started (idempotent, deterministic)
    rea.evaluate_due_reminders(conn)
    data = rea.get_active_reminders_for_elder(conn, int(elderly["id"]))
    return jsonify({"ok": True, **data}), 200


@reminders_api_bp.post("/api/reminders/<int:reminder_id>/respond")
@login_required
@role_required("elderly")
def api_reminders_respond(reminder_id: int):
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": False, "error": "No elderly profile found."}), 404

    payload = request.get_json(silent=True) or {}
    action = str(payload.get("action") or "").strip().lower()
    res = rea.respond_to_reminder(
        conn,
        reminder_id,
        int(elderly["id"]),
        action,
        actor_name=session.get("name", elderly["display_name"]),
    )
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Could not update reminder.")}), res.get("status_code", 400)
    return jsonify(res), 200


@reminders_api_bp.get("/api/reminders/caregiver-escalations")
@login_required
@role_required("caregiver")
def api_reminders_caregiver_escalations():
    conn = get_db()
    escalations = rea.get_caregiver_escalations(conn, int(session["user_id"]))
    return jsonify({"ok": True, "escalations": escalations, "count": len(escalations)}), 200


@reminders_api_bp.post("/api/reminders/<int:reminder_id>/assist")
@login_required
@role_required("caregiver")
def api_reminders_assist(reminder_id: int):
    conn = get_db()
    res = rea.resolve_escalation_by_caregiver(
        conn,
        reminder_id,
        int(session["user_id"]),
        caregiver_name=session.get("name", "Caregiver"),
    )
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Could not resolve escalation.")}), res.get("status_code", 400)
    return jsonify(res), 200


@reminders_api_bp.get("/api/caregiver/elder-reminder-settings")
@login_required
@role_required("caregiver")
def api_get_elder_reminder_settings():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "No elder selected."}), 404

    row = conn.execute(
        """
        SELECT id, display_name,
               COALESCE(nudge_delay_mins, 5) AS nudge_delay_mins,
               COALESCE(escalate_delay_mins, 10) AS escalate_delay_mins
        FROM elderly_profiles WHERE id = ?
        """,
        (eid,),
    ).fetchone()
    if row is None:
        return jsonify({"ok": False, "error": "Elder not found."}), 404
    return (
        jsonify(
            {
                "ok": True,
                "elderly_id": int(row["id"]),
                "display_name": row["display_name"],
                "nudge_delay_mins": int(row["nudge_delay_mins"]),
                "escalate_delay_mins": int(row["escalate_delay_mins"]),
                "limits": {
                    "min_nudge": rea.MIN_NUDGE_MINS,
                    "max_nudge": rea.MAX_NUDGE_MINS,
                    "min_escalate": rea.MIN_ESCALATE_MINS,
                    "max_escalate": rea.MAX_ESCALATE_MINS,
                    "max_snoozes": rea.MAX_SNOOZES,
                },
            }
        ),
        200,
    )


@reminders_api_bp.post("/api/caregiver/elder-reminder-settings")
@login_required
@role_required("caregiver")
def api_update_elder_reminder_settings():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "No elder selected."}), 404
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden: elder belongs to another family."}), 403

    nudge, escalate, err = rea.validate_reminder_intervals(
        payload.get("nudge_delay_mins"),
        payload.get("escalate_delay_mins"),
    )
    if err:
        return jsonify({"ok": False, "error": err}), 400

    conn.execute(
        """
        UPDATE elderly_profiles
        SET nudge_delay_mins = ?, escalate_delay_mins = ?, updated_at = datetime('now', 'localtime')
        WHERE id = ?
        """,
        (nudge, escalate, eid),
    )
    conn.commit()
    return (
        jsonify(
            {
                "ok": True,
                "elderly_id": eid,
                "nudge_delay_mins": nudge,
                "escalate_delay_mins": escalate,
                "message": f"Reminder timing updated ({nudge} min nudge · {escalate} min escalation).",
            }
        ),
        200,
    )


@reminders_api_bp.post("/api/reminders/send-now")
@login_required
@role_required("caregiver")
def api_reminders_send_now():
    """Caregiver 1-click manual 'Remind Medicine' button.

    Immediately activates today's IST reminder_events row (stage='due_1', status='active')
    so the elder's web screen pops up the Reminder Card + chime + spoken TTS within 5s
    AND the ESP32 SAATHI OLED + solid LED trigger within 1.5s.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from services.audit_logger import log_agent_action

    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please register or select an elder first."}), 400
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden: elder belongs to another family."}), 403

    raw_med_id = payload.get("med_id")
    if raw_med_id is not None and str(raw_med_id).strip() != "":
        try:
            med_id = int(raw_med_id)
        except ValueError:
            return jsonify({"ok": False, "error": "Invalid med_id."}), 400
        med = conn.execute(
            """
            SELECT m.id, m.elderly_id, m.medication_name, m.dosage, m.scheduled_time,
                   m.approval_status, m.last_taken_status, ep.display_name
            FROM medication_schedules m
            JOIN elderly_profiles ep ON ep.id = m.elderly_id
            WHERE m.id = ? AND m.elderly_id = ? AND m.is_active = 1
            LIMIT 1
            """,
            (med_id, eid),
        ).fetchone()
    else:
        med = conn.execute(
            """
            SELECT m.id, m.elderly_id, m.medication_name, m.dosage, m.scheduled_time,
                   m.approval_status, m.last_taken_status, ep.display_name
            FROM medication_schedules m
            JOIN elderly_profiles ep ON ep.id = m.elderly_id
            WHERE m.elderly_id = ? AND m.is_active = 1 AND m.approval_status = 'approved'
              AND m.last_taken_status = 'unconfirmed'
            ORDER BY m.scheduled_time ASC, m.id ASC
            LIMIT 1
            """,
            (eid,),
        ).fetchone()

    if med is None:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "No pending approved medicine to remind right now (all taken or none scheduled).",
                }
            ),
            404,
        )
    if med["approval_status"] != "approved":
        return jsonify({"ok": False, "error": "Approve this medicine first before sending a reminder."}), 400

    now_dt = datetime.now(ZoneInfo("Asia/Kolkata"))
    due_date = now_dt.date().isoformat()
    now_iso = now_dt.isoformat(timespec="seconds")
    med_id = int(med["id"])
    med_name = med["medication_name"]
    dosage = med["dosage"] or ""
    elder_name = med["display_name"] or "Elder"
    sender_name = (session.get("name") or "Caregiver").split()[0]

    # Reset medicine to unconfirmed only if not already confirmed; if confirmed, inform caregiver cleanly
    if med["last_taken_status"] == "confirmed":
        return jsonify({"ok": False, "error": f"{med_name} is already marked taken today."}), 409

    conn.execute(
        """
        INSERT INTO reminder_events (
            elderly_id, item_type, item_id, item_title, item_meta,
            due_date, scheduled_time, stage, status, snooze_count,
            snooze_until, last_notified_at, escalated_at, created_at
        )
        VALUES (?, 'medicine', ?, ?, ?, ?, ?, 'due_1', 'active', 0, NULL, ?, NULL, ?)
        ON CONFLICT(item_type, item_id, due_date) DO UPDATE SET
            stage = 'due_1',
            status = 'active',
            snooze_until = NULL,
            last_notified_at = excluded.last_notified_at
        """,
        (eid, med_id, med_name, dosage, due_date, med["scheduled_time"], now_iso, now_iso),
    )
    rem_row = conn.execute(
        "SELECT id FROM reminder_events WHERE item_type = 'medicine' AND item_id = ? AND due_date = ?",
        (med_id, due_date),
    ).fetchone()
    rem_id = int(rem_row["id"]) if rem_row else None

    log_agent_action(
        conn,
        elderly_id=eid,
        agent_name=rea.REMINDER_AGENT_NAME,
        action_type="manual_reminder_sent",
        summary=f"[{elder_name}] {sender_name} sent a live reminder for {med_name} ({dosage}).",
        related_table="reminder_events",
        related_record_id=rem_id,
        metadata={"elder_name": elder_name, "med_id": med_id, "med_name": med_name, "requires_approval": 0},
        created_at=now_iso,
    )
    conn.commit()

    return (
        jsonify(
            {
                "ok": True,
                "reminder_id": rem_id,
                "med_id": med_id,
                "medication_name": med_name,
                "message": f"Live reminder sent to {elder_name} for {med_name}!",
            }
        ),
        200,
    )
