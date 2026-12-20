"""Caregiver REST API Blueprint — Multi-Elder CRUD (Max 3), Overview, PIN, Tasks & Alerts."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from flask import Blueprint, jsonify, request, session
from werkzeug.security import generate_password_hash

from database.db import get_db
from routes.medicines_api import fetch_medicines_and_summary
from services.audit_logger import log_agent_action
from services.auth_helpers import (
    MAX_ELDERS_PER_CAREGIVER,
    caregiver_owns_elder,
    generate_unique_login_code,
    generate_unique_numeric_pin,
    get_authorized_elder_id,
    get_caregiver_elders,
    get_elder_by_id,
    is_pin_unique_among_elders,
    is_primary_caregiver_for_elder,
    is_valid_elder_pin,
    login_required,
    role_required,
    short_name,
)

caregiver_api_bp = Blueprint("caregiver_api", __name__)

VALID_LANGUAGES = frozenset({"english", "hindi", "hinglish"})
TIME_24H_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _format_time_label(time_24h: str) -> str:
    return datetime.strptime(time_24h, "%H:%M").strftime("%I:%M %p")


@caregiver_api_bp.get("/api/caregiver/elders")
@login_required
@role_required("caregiver")
def api_list_elders():
    conn = get_db()
    elders = get_caregiver_elders(conn, int(session["user_id"]))
    active_id, _, _ = get_authorized_elder_id(conn)
    return (
        jsonify(
            {
                "ok": True,
                "elders": elders,
                "active_elderly_id": active_id,
                "count": len(elders),
                "max_limit": MAX_ELDERS_PER_CAREGIVER,
                "can_add_more": len(elders) < MAX_ELDERS_PER_CAREGIVER,
            }
        ),
        200,
    )


VALID_BLOOD_GROUPS = frozenset({"A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"})
LANG_ALIAS = {"en": "english", "hi": "hindi", "english": "english", "hindi": "hindi", "hinglish": "hinglish"}


def _clean_10_digits(raw: str | None) -> str:
    return re.sub(r"\D+", "", str(raw or ""))


@caregiver_api_bp.post("/api/caregiver/elders")
@login_required
@role_required("caregiver")
def api_register_elder():
    conn = get_db()
    caregiver_user_id = int(session["user_id"])
    existing = get_caregiver_elders(conn, caregiver_user_id)
    if len(existing) >= MAX_ELDERS_PER_CAREGIVER:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": f"Limit reached ({MAX_ELDERS_PER_CAREGIVER}/{MAX_ELDERS_PER_CAREGIVER}). Each caregiver account can manage up to {MAX_ELDERS_PER_CAREGIVER} elderly profiles.",
                }
            ),
            400,
        )

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Request body must be valid JSON."}), 400

    field_errors: dict[str, str] = {}
    full_name = str(payload.get("full_name") or "").strip()
    display_name = str(payload.get("display_name") or "").strip() or short_name(full_name)
    relationship = str(payload.get("relationship") or "").strip()
    raw_lang = str(payload.get("language_pref") or "").strip().lower()
    language_pref = LANG_ALIAS.get(raw_lang, "")
    blood_group = str(payload.get("blood_group") or "").strip().upper()
    emergency_contact = _clean_10_digits(payload.get("emergency_contact_phone"))
    medical_notes = str(payload.get("medical_conditions") or "").strip() or None
    custom_pin = str(payload.get("pin") or "").strip()
    temp_password = ""

    if len(full_name) < 2:
        field_errors["elFullName"] = "Elder's full name must be at least 2 characters."
    if not relationship:
        field_errors["elRelationship"] = "Relationship is required."
    age: int | None = None
    try:
        age = int(str(payload.get("age") if payload.get("age") is not None else "").strip())
        if not (40 <= age <= 120):
            raise ValueError()
    except ValueError:
        field_errors["elAge"] = "Age must be between 40 and 120."
    if blood_group not in VALID_BLOOD_GROUPS:
        field_errors["elBlood"] = "Select a valid blood group."
    if not language_pref:
        field_errors["elLang"] = "Select a valid language preference."
    if len(emergency_contact) != 10:
        field_errors["elPhone"] = "Enter a valid 10-digit emergency number."
    if custom_pin and not is_valid_elder_pin(custom_pin):
        field_errors["elPin"] = "PIN must be exactly 4 numeric digits (0–9)."

    raw_meds = payload.get("medicines") or []
    clean_meds = []
    if not isinstance(raw_meds, list) or len(raw_meds) == 0:
        field_errors["medicines"] = "Add at least 1 complete medicine."
    else:
        for i, m in enumerate(raw_meds):
            if not isinstance(m, dict):
                continue
            m_name = str(m.get("medication_name") or "").strip()
            m_dosage = str(m.get("dosage") or "").strip()
            m_time = str(m.get("scheduled_time") or "").strip()
            m_inst = str(m.get("instructions") or "").strip()
            if not (m_name and m_dosage and TIME_24H_RE.match(m_time) and m_inst):
                field_errors[f"med_{i}"] = "Every medicine row needs Name, Dosage, Time, and Instructions."
            else:
                clean_meds.append({"medication_name": m_name, "dosage": m_dosage, "scheduled_time": m_time, "instructions": m_inst, "purpose": str(m.get("purpose") or "Daily Care").strip()})
        if not clean_meds and "medicines" not in field_errors:
            field_errors["medicines"] = "Add at least 1 complete medicine."

    raw_tasks = payload.get("tasks") or []
    clean_tasks = []
    if isinstance(raw_tasks, list):
        for i, t in enumerate(raw_tasks):
            if not isinstance(t, dict):
                continue
            t_title = str(t.get("title") or "").strip()
            t_time = str(t.get("scheduled_time") or "").strip()
            t_notes = str(t.get("notes") or "").strip() or None
            if not t_title and not t_time and not t_notes:
                continue
            if not t_title or not TIME_24H_RE.match(t_time):
                field_errors[f"task_{i}"] = "Added task rows must include Title and Scheduled Time."
            else:
                clean_tasks.append({"title": t_title, "scheduled_time": t_time, "notes": t_notes})

    if field_errors:
        return jsonify({"ok": False, "error": next(iter(field_errors.values())), "field_errors": field_errors}), 400

    if custom_pin:
        if not is_pin_unique_among_elders(conn, custom_pin):
            return jsonify({"ok": False, "error": "That 4-digit PIN is already in use. Leave blank to auto-generate a unique PIN.", "field_errors": {"elPin": "Choose a different 4-digit numeric PIN."}}), 409
        temp_password = custom_pin
    else:
        temp_password = generate_unique_numeric_pin(conn)

    raw_meds = clean_meds
    raw_tasks = clean_tasks
    login_code = generate_unique_login_code(conn)
    synthetic_email = f"{login_code.lower()}@apnatva.local"
    now = _now_iso()

    try:
        conn.execute("BEGIN")
        user_cur = conn.execute(
            """
            INSERT INTO users (
                full_name, email, login_code, password_hash, phone, role,
                language_pref, is_active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'elderly', ?, 1, ?, ?)
            """,
            (
                f"{full_name} ({display_name})" if display_name.lower() not in full_name.lower() else full_name,
                synthetic_email, login_code, generate_password_hash(temp_password),
                emergency_contact, language_pref, now, now,
            ),
        )
        new_user_id = int(user_cur.lastrowid)
        ep_cur = conn.execute(
            """
            INSERT INTO elderly_profiles (
                user_id, primary_caregiver_id, display_name, age, blood_group,
                medical_conditions, emergency_contact_phone, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (new_user_id, caregiver_user_id, display_name, age, blood_group, medical_notes, emergency_contact, now, now),
        )
        new_elderly_id = int(ep_cur.lastrowid)
        cg_cur = conn.execute(
            """
            INSERT INTO caregivers (
                user_id, elderly_id, relationship, is_primary, can_approve_meds,
                availability_status, created_at, updated_at
            )
            VALUES (?, ?, ?, 1, 1, 'available', ?, ?)
            """,
            (caregiver_user_id, new_elderly_id, relationship, now, now),
        )
        new_caregiver_id = int(cg_cur.lastrowid)
        conn.execute(
            """
            INSERT OR IGNORE INTO elder_caregivers (elderly_id, caregiver_id, role, status, requested_at, responded_at, responded_by)
            VALUES (?, ?, 'primary', 'approved', ?, ?, ?)
            """,
            (new_elderly_id, new_caregiver_id, now, now, caregiver_user_id),
        )

        meds_created = 0
        for m in raw_meds:
            if not isinstance(m, dict):
                continue
            m_name = str(m.get("medication_name") or "").strip()
            m_time = str(m.get("scheduled_time") or "").strip()
            if not m_name or not TIME_24H_RE.match(m_time):
                continue
            m_inst = str(m.get("instructions") or "As directed").strip()
            conn.execute(
                """
                INSERT OR IGNORE INTO medication_schedules (
                    elderly_id, approved_by_caregiver_id, medication_name, dosage,
                    purpose, scheduled_time, scheduled_time_label, frequency,
                    instructions, instructions_hi, instructions_hinglish,
                    approval_status, is_active, last_taken_status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'Daily', ?, ?, ?, 'approved', 1, 'unconfirmed', ?, ?)
                """,
                (
                    new_elderly_id, new_caregiver_id, m_name,
                    str(m.get("dosage") or "1 tablet").strip(),
                    str(m.get("purpose") or "Daily Care").strip(),
                    m_time, _format_time_label(m_time),
                    m_inst, m_inst, m_inst, now, now,
                ),
            )
            meds_created += 1

        tasks_created = 0
        today_str = datetime.now().strftime("%Y-%m-%d")
        for t in raw_tasks:
            if not isinstance(t, dict):
                continue
            t_title = str(t.get("title") or "").strip()
            if not t_title:
                continue
            t_time = str(t.get("scheduled_time") or "09:00").strip()
            due_at = f"{today_str}T{t_time}:00" if TIME_24H_RE.match(t_time) else f"{today_str}T09:00:00"
            conn.execute(
                """
                INSERT INTO tasks (elderly_id, assigned_caregiver_id, title, description, category, priority, due_at, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'routine', 'normal', ?, 'pending', ?, ?)
                """,
                (new_elderly_id, new_caregiver_id, t_title, str(t.get("notes") or "").strip() or None, due_at, now, now),
            )
            tasks_created += 1

        log_agent_action(
            conn,
            elderly_id=new_elderly_id,
            agent_name="Family Coordination Agent",
            action_type="elder_registered",
            summary=f"[{display_name}] Registered ({login_code}) with {meds_created} medicine(s) and {tasks_created} task(s).",
            related_table="elderly_profiles",
            related_record_id=new_elderly_id,
            metadata={"login_code": login_code, "medicines_created": meds_created, "tasks_created": tasks_created},
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Database error: {exc}"}), 500

    session["active_elderly_id"] = new_elderly_id
    updated_elders = get_caregiver_elders(conn, caregiver_user_id)
    return (
        jsonify(
            {
                "ok": True,
                "message": f"{display_name} registered successfully!",
                "elder": get_elder_by_id(conn, new_elderly_id),
                "login_code": login_code,
                "temp_password": temp_password,
                "count": len(updated_elders),
                "max_limit": MAX_ELDERS_PER_CAREGIVER,
            }
        ),
        201,
    )


@caregiver_api_bp.post("/api/caregiver/active-elder")
@login_required
@role_required("caregiver")
def api_set_active_elder():
    payload = request.get_json(silent=True) or {}
    if payload.get("elderly_id") is None:
        return jsonify({"ok": False, "error": "elderly_id is required."}), 400
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    session["active_elderly_id"] = eid
    return jsonify({"ok": True, "active_elderly_id": eid, "elder": get_elder_by_id(conn, eid)}), 200


@caregiver_api_bp.post("/api/caregiver/elder-pin")
@login_required
@role_required("caregiver")
def api_reset_elder_pin():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "No elder selected."}), 404
    if not is_primary_caregiver_for_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Only the Primary Caregiver can reset the elder's PIN."}), 403

    raw_new_pin = str(payload.get("new_pin") or "").strip()
    elder = get_elder_by_id(conn, eid)
    if raw_new_pin:
        if not is_valid_elder_pin(raw_new_pin):
            return jsonify({"ok": False, "error": "PIN must be exactly 4 numeric digits (0–9)."}), 400
        if not is_pin_unique_among_elders(conn, raw_new_pin, exclude_user_id=elder["user_id"]):
            return jsonify({"ok": False, "error": "That 4-digit PIN is already in use. Leave blank for a unique PIN."}), 409
        new_pin = raw_new_pin
    else:
        new_pin = generate_unique_numeric_pin(conn, exclude_user_id=elder["user_id"])
    conn.execute(
        "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
        (generate_password_hash(new_pin), _now_iso(), elder["user_id"]),
    )
    log_agent_action(
        conn,
        elderly_id=eid,
        agent_name="Family Coordination Agent",
        action_type="pin_reset",
        summary=f"[{elder['display_name']}] Login PIN reset ({elder['login_code']}).",
        related_table="users",
        related_record_id=elder["user_id"],
        metadata={"login_code": elder["login_code"]},
    )
    conn.commit()
    return jsonify({"ok": True, "elderly_id": eid, "login_code": elder["login_code"], "new_pin": new_pin, "message": f"PIN updated for {elder['display_name']}."}), 200


@caregiver_api_bp.get("/api/tasks")
@login_required
@role_required("elderly", "caregiver")
def api_get_tasks():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": True, "tasks": []}), 200
    query = "SELECT id, elderly_id, title, description, category, priority, due_at, status FROM tasks WHERE elderly_id = ?"
    if session.get("role") != "caregiver":
        query += " AND status != 'draft' AND status != 'cancelled'"
    query += " ORDER BY due_at ASC, id ASC"
    rows = conn.execute(query, (eid,)).fetchall()
    return jsonify({"ok": True, "elderly_id": eid, "tasks": [dict(r) for r in rows]}), 200


@caregiver_api_bp.get("/api/appointments")
@login_required
@role_required("elderly", "caregiver")
def api_get_appointments():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": True, "appointments": []}), 200
    query = "SELECT id, elderly_id, doctor_name, specialty, clinic_name, appointment_at, notes, status FROM appointments WHERE elderly_id = ?"
    if session.get("role") != "caregiver":
        query += " AND status != 'draft' AND status != 'cancelled'"
    query += " ORDER BY appointment_at ASC, id ASC"
    rows = conn.execute(query, (eid,)).fetchall()
    return jsonify({"ok": True, "elderly_id": eid, "appointments": [dict(r) for r in rows]}), 200


def _build_analytics_series(
    conn: sqlite3.Connection,
    elderly_id: int,
    adherence_percent: int,
    meds_summary: dict[str, Any],
) -> dict[str, Any]:
    """Build real, elder-scoped ActivityRibbon series for Caregiver Analytics.

    Returns 3 interactive series built strictly from live SQLite records:
    - adherence: 14-day daily adherence trend ending cleanly at today's actual %
    - interactions: 14-day count of real care actions logged (meds, tasks, voice)
    - voice: 14-day count of Voice Companion interactions
    """
    today = datetime.now().date()
    day_keys = [(today - timedelta(days=offset)).isoformat() for offset in range(13, -1, -1)]
    day_labels = [(today - timedelta(days=offset)).strftime("%d %b") for offset in range(13, -1, -1)]

    since_iso = f"{day_keys[0]}T00:00:00"
    rows = conn.execute(
        """
        SELECT agent_name, action_type, created_at
        FROM agent_activity_logs
        WHERE elderly_id = ? AND created_at >= ?
        ORDER BY created_at ASC
        """,
        (elderly_id, since_iso),
    ).fetchall()

    interactions_by_day = {k: 0 for k in day_keys}
    voice_by_day = {k: 0 for k in day_keys}
    med_confirm_by_day = {k: 0 for k in day_keys}
    med_skip_by_day = {k: 0 for k in day_keys}

    for r in rows:
        day_key = str(r["created_at"] or "")[:10]
        if day_key not in interactions_by_day:
            continue
        interactions_by_day[day_key] += 1
        agent_name = str(r["agent_name"] or "")
        action_type = str(r["action_type"] or "")
        if "Voice" in agent_name:
            voice_by_day[day_key] += 1
        if action_type in {"medicine_confirm", "medicine_confirmed"}:
            med_confirm_by_day[day_key] += 1
        elif action_type in {"medicine_skip", "medicine_skipped"}:
            med_skip_by_day[day_key] += 1

    # Today's real medication counts
    total_approved = max(0, int(meds_summary.get("total", 0)))
    confirmed_today = max(0, int(meds_summary.get("confirmed", 0)))
    interactions_by_day[day_keys[-1]] = max(interactions_by_day[day_keys[-1]], confirmed_today)

    # Adherence series: real % on days with logged responses, 0 otherwise, today exact
    adherence_points = []
    for i, k in enumerate(day_keys):
        if i == len(day_keys) - 1:
            pct = int(adherence_percent)
        else:
            c = med_confirm_by_day[k]
            s = med_skip_by_day[k]
            if c + s > 0:
                pct = round((c / (c + s)) * 100)
            elif total_approved > 0 and interactions_by_day[k] > 0:
                pct = min(100, round((interactions_by_day[k] / total_approved) * 100))
            else:
                pct = 0
        adherence_points.append({"label": day_labels[i], "value": pct})

    # Also build an honest intraday 12-hour ribbon (08:00 -> 19:00) for Today's Activity
    today_iso = today.isoformat()
    hour_buckets = {h: 0 for h in range(8, 22)}
    med_hour_rows = conn.execute(
        """
        SELECT scheduled_time, last_taken_status, last_taken_at
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
        """,
        (elderly_id,),
    ).fetchall()
    for m in med_hour_rows:
        if m["last_taken_status"] == "confirmed":
            ts = str(m["last_taken_at"] or "")
            if ts.startswith(today_iso) and len(ts) >= 13 and ts[11:13].isdigit():
                hr = max(8, min(21, int(ts[11:13])))
                hour_buckets[hr] += 1
            elif m["scheduled_time"] and str(m["scheduled_time"])[:2].isdigit():
                hr = max(8, min(21, int(str(m["scheduled_time"])[:2])))
                hour_buckets[hr] += 1

    for r in rows:
        ts = str(r["created_at"] or "")
        if ts.startswith(today_iso) and len(ts) >= 13 and ts[11:13].isdigit():
            hr = max(8, min(21, int(ts[11:13])))
            hour_buckets[hr] += 1

    today_hourly_points = [
        {"label": f"{h:02d}:00", "value": hour_buckets[h]} for h in range(8, 22)
    ]

    interaction_points = [
        {"label": day_labels[i], "value": interactions_by_day[k]} for i, k in enumerate(day_keys)
    ]
    voice_points = [
        {"label": day_labels[i], "value": voice_by_day[k]} for i, k in enumerate(day_keys)
    ]

    # Build real SQLite datasets for the 3 interactive <ContextMeter /> dials
    today_tasks = conn.execute(
        "SELECT status FROM tasks WHERE elderly_id = ? AND status != 'draft'",
        (elderly_id,),
    ).fetchall()
    tasks_done = sum(1 for t in today_tasks if t["status"] == "completed")
    tasks_pending = sum(1 for t in today_tasks if t["status"] in ("pending", "in_progress"))
    tasks_cancelled = sum(1 for t in today_tasks if t["status"] == "cancelled")

    today_rem_rows = conn.execute(
        """
        SELECT stage, status, item_type
        FROM reminder_events
        WHERE elderly_id = ? AND due_date = ?
        """,
        (elderly_id, today_iso),
    ).fetchall()
    rem_active = sum(1 for r in today_rem_rows if r["status"] == "active")
    rem_snoozed = sum(1 for r in today_rem_rows if r["status"] == "snoozed")
    rem_confirmed = sum(1 for r in today_rem_rows if r["status"] in ("confirmed", "resolved_by_caregiver"))
    rem_missed = sum(1 for r in today_rem_rows if r["status"] == "missed")
    rem_skipped = sum(1 for r in today_rem_rows if r["status"] == "skipped")

    med_confirmed = int(meds_summary.get("confirmed", 0))
    med_pending = int(meds_summary.get("unconfirmed", 0))
    med_skipped = int(meds_summary.get("skipped", 0))
    total_meds = int(meds_summary.get("total", 0))

    total_care_items = max(1, med_confirmed + med_pending + med_skipped + tasks_done + tasks_pending)
    completion_done = med_confirmed + tasks_done
    completion_skipped = med_skipped + tasks_cancelled
    completion_missed = rem_missed
    completion_pending = max(0, (med_pending + tasks_pending) - completion_missed)

    # Agent activity breakdown over past 14 days
    agent_buckets = {
        "Medication": 0,
        "Voice": 0,
        "Routine": 0,
        "Escalation": 0,
        "Emergency": 0,
    }
    for r in rows:
        name = str(r["agent_name"] or "")
        if "Voice" in name:
            agent_buckets["Voice"] += 1
        elif "Medication" in name:
            agent_buckets["Medication"] += 1
        elif "Routine" in name:
            agent_buckets["Routine"] += 1
        elif "Reminder" in name or "Escalation" in name:
            agent_buckets["Escalation"] += 1
        elif "Emergency" in name:
            agent_buckets["Emergency"] += 1
    agent_total = sum(agent_buckets.values())
    agent_limit = max(10, int(((agent_total + 9) // 10) * 10))

    care_meters = {
        "completion": {
            "title": "Today's Care Budget",
            "limit": total_care_items,
            "unit": "items",
            "compactSuffix": "done",
            "remainingLabel": "Still pending",
            "items": [
                {
                    "key": "taken",
                    "label": "Taken & Completed",
                    "tokens": completion_done,
                    "color": "#059669",
                    "href": "/caregiver/medicines",
                    "cta": "View medicines →",
                    "note": f"{med_confirmed} dose(s) confirmed and {tasks_done} task(s) finished today.",
                },
                {
                    "key": "pending",
                    "label": "Upcoming / Pending",
                    "tokens": completion_pending,
                    "color": "#1E40AF",
                    "href": "/caregiver/routine",
                    "cta": "Open schedule →",
                    "note": f"{med_pending} medicine(s) and {tasks_pending} task(s) remaining on today's plan.",
                },
                {
                    "key": "missed",
                    "label": "Missed / Escalated",
                    "tokens": completion_missed,
                    "color": "#D97706",
                    "href": "/caregiver/notifications",
                    "cta": "Review alerts →",
                    "note": f"{rem_missed} unanswered reminder(s) currently escalated to you.",
                },
                {
                    "key": "skipped",
                    "label": "Skipped Today",
                    "tokens": completion_skipped,
                    "color": "#E11D48",
                    "href": "/caregiver/medicines",
                    "cta": "Check skipped →",
                    "note": f"{med_skipped} skipped dose(s) logged with caregiver notice.",
                },
            ],
        },
        "reminders": {
            "title": "Reminder Pipeline",
            "limit": max(1, len(today_rem_rows) or total_meds or 1),
            "unit": "alerts",
            "compactSuffix": "tracked",
            "remainingLabel": "Not triggered yet",
            "items": [
                {
                    "key": "rem_confirmed",
                    "label": "Confirmed on Prompt",
                    "tokens": rem_confirmed,
                    "color": "#059669",
                    "href": "/caregiver/medicines",
                    "cta": "View doses →",
                    "note": "Reminders confirmed directly or assisted by caregiver.",
                },
                {
                    "key": "rem_active",
                    "label": "Active Now",
                    "tokens": rem_active,
                    "color": "#1E40AF",
                    "href": "/caregiver/medicines",
                    "cta": "Open schedule →",
                    "note": "Currently waiting for the elder's tap (Stage 1 or 2).",
                },
                {
                    "key": "rem_snoozed",
                    "label": "Snoozed",
                    "tokens": rem_snoozed,
                    "color": "#D97706",
                    "href": "/caregiver/access",
                    "cta": "Tune timing →",
                    "note": "Paused temporarily — max 2 snoozes before escalation.",
                },
                {
                    "key": "rem_missed",
                    "label": "Escalated / Skipped",
                    "tokens": rem_missed + rem_skipped,
                    "color": "#E11D48",
                    "href": "/caregiver/notifications",
                    "cta": "Check inbox →",
                    "note": f"{rem_missed} escalated and {rem_skipped} skipped today.",
                },
            ],
        },
        "agents": {
            "title": "14-Day Agent Load",
            "limit": agent_limit,
            "unit": "actions",
            "compactSuffix": "logged",
            "remainingLabel": "Headroom",
            "items": [
                {
                    "key": "ag_med",
                    "label": "Medication Agent",
                    "tokens": agent_buckets["Medication"],
                    "color": "#059669",
                    "href": "/caregiver/audit",
                    "cta": "Inspect log →",
                    "note": "Dose confirmations, approvals, and adherence updates.",
                },
                {
                    "key": "ag_voice",
                    "label": "Voice Companion",
                    "tokens": agent_buckets["Voice"],
                    "color": "#7C3AED",
                    "href": "/caregiver/audit",
                    "cta": "Inspect log →",
                    "note": "Natural spoken check-ins and multilingual replies.",
                },
                {
                    "key": "ag_routine",
                    "label": "Routine Agent",
                    "tokens": agent_buckets["Routine"],
                    "color": "#1E40AF",
                    "href": "/caregiver/routine",
                    "cta": "Open routine →",
                    "note": "Daily tasks, appointments, and voice approval drafts.",
                },
                {
                    "key": "ag_esc",
                    "label": "Reminder Escalation",
                    "tokens": agent_buckets["Escalation"],
                    "color": "#D97706",
                    "href": "/caregiver/access",
                    "cta": "Adjust delays →",
                    "note": "Deterministic IST nudges and missed-dose escalations.",
                },
                {
                    "key": "ag_sos",
                    "label": "Emergency SOS",
                    "tokens": agent_buckets["Emergency"],
                    "color": "#BE123C",
                    "href": "/caregiver/emergency",
                    "cta": "View history →",
                    "note": "Deterministic SOS triggers, acknowledgments & resolves.",
                },
            ],
        },
    }

    return {
        "care_meters": care_meters,
        "adherence": {
            "label": "Adherence score (14 days)",
            "unit": "%",
            "color": "#1E40AF",
            "points": adherence_points,
            "total": int(adherence_percent),
            "peak": max((p["value"] for p in adherence_points), default=0),
            "avg": round(sum(p["value"] for p in adherence_points) / max(len(adherence_points), 1)),
        },
        "interactions": {
            "label": "Care activity (14 days)",
            "unit": "actions",
            "color": "#6366F1",
            "points": interaction_points,
            "total": sum(p["value"] for p in interaction_points),
            "peak": max((p["value"] for p in interaction_points), default=0),
            "avg": round(sum(p["value"] for p in interaction_points) / max(len(interaction_points), 1), 1),
        },
        "hourly": {
            "label": "Today's activity rhythm",
            "unit": "events",
            "color": "#059669",
            "points": today_hourly_points,
            "total": sum(p["value"] for p in today_hourly_points),
            "peak": max((p["value"] for p in today_hourly_points), default=0),
            "avg": round(sum(p["value"] for p in today_hourly_points) / max(len(today_hourly_points), 1), 1),
        },
        "voice": {
            "label": "Voice check-ins (14 days)",
            "unit": "turns",
            "color": "#7C3AED",
            "points": voice_points,
            "total": sum(p["value"] for p in voice_points),
            "peak": max((p["value"] for p in voice_points), default=0),
            "avg": round(sum(p["value"] for p in voice_points) / max(len(voice_points), 1), 1),
        },
    }


@caregiver_api_bp.get("/api/caregiver/overview")
@login_required
@role_required("caregiver")
def api_caregiver_overview():
    conn = get_db()
    cg_uid = int(session["user_id"])
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status

    elders = get_caregiver_elders(conn, cg_uid)
    if eid is None:
        return (
            jsonify(
                {
                    "ok": True, "elderly": None, "elders": elders, "max_limit": MAX_ELDERS_PER_CAREGIVER,
                    "kpis": {"adherence_percent": 0, "taken": 0, "remaining": 0, "skipped": 0, "total_approved": 0, "pending_approval": 0, "unread_notifications": 0},
                    "tasks": [], "appointments": [], "notifications": [], "audit_logs": [], "timestamp": _now_iso(),
                }
            ),
            200,
        )

    elderly = get_elder_by_id(conn, eid)
    _, summary = fetch_medicines_and_summary(conn, eid, include_pending=True)
    tasks = [dict(r) for r in conn.execute("SELECT id, title, description, category, priority, due_at, status FROM tasks WHERE elderly_id = ? ORDER BY due_at ASC, id ASC LIMIT 20", (eid,)).fetchall()]
    appointments = [dict(r) for r in conn.execute("SELECT id, doctor_name, specialty, clinic_name, appointment_at, notes, status FROM appointments WHERE elderly_id = ? ORDER BY appointment_at ASC, id ASC LIMIT 12", (eid,)).fetchall()]

    drafts: list[dict[str, Any]] = []
    for t in tasks:
        if t["status"] == "draft":
            drafts.append({"kind": "task", "id": t["id"], "title": t["title"], "when": t["due_at"], "notes": t["description"]})
    for a in appointments:
        if a["status"] == "draft":
            drafts.append({"kind": "appointment", "id": a["id"], "title": a["doctor_name"], "when": a["appointment_at"], "notes": a["notes"]})

    notif_rows = conn.execute(
        """
        SELECT n.id, n.elderly_id, n.notification_type, n.title, n.message, n.priority,
               n.is_read, n.status, n.created_at, n.read_at, ep.display_name AS elder_name
        FROM notifications n
        LEFT JOIN elderly_profiles ep ON ep.id = n.elderly_id
        WHERE n.elderly_id = ? AND COALESCE(n.recipient_role, 'caregiver') = 'caregiver'
        ORDER BY n.is_read ASC, n.created_at DESC, n.id DESC
        LIMIT 20
        """,
        (eid,),
    ).fetchall()
    notifications = [
        {
            "id": int(r["id"]), "elderly_id": int(r["elderly_id"]) if r["elderly_id"] else None,
            "elder_name": r["elder_name"] or elderly["display_name"],
            "notification_type": r["notification_type"], "title": r["title"], "message": r["message"],
            "priority": r["priority"], "is_read": bool(r["is_read"]), "status": r["status"],
            "created_at": r["created_at"], "read_at": r["read_at"],
        }
        for r in notif_rows
    ]

    log_rows = conn.execute(
        """
        SELECT l.id, l.elderly_id, l.agent_name, l.action_type, l.summary,
               l.metadata_json, l.status, l.created_at, ep.display_name AS elder_name
        FROM agent_activity_logs l
        LEFT JOIN elderly_profiles ep ON ep.id = l.elderly_id
        WHERE l.elderly_id = ?
        ORDER BY l.created_at DESC, l.id DESC
        LIMIT 15
        """,
        (eid,),
    ).fetchall()
    audit_logs = []
    for r in log_rows:
        meta: dict[str, Any] = {}
        if r["metadata_json"]:
            try:
                parsed = json.loads(r["metadata_json"])
                if isinstance(parsed, dict):
                    meta = parsed
            except json.JSONDecodeError:
                pass
        audit_logs.append(
            {
                "id": int(r["id"]), "elderly_id": int(r["elderly_id"]) if r["elderly_id"] else None,
                "elder_name": r["elder_name"] or elderly["display_name"],
                "agent_name": r["agent_name"], "action_type": r["action_type"],
                "intent": meta.get("intent") or r["action_type"],
                "requires_approval": bool(meta.get("requires_approval", 0)),
                "summary": r["summary"], "status": r["status"], "created_at": r["created_at"],
            }
        )

    analytics = _build_analytics_series(conn, eid, summary["adherence_percent"], summary)

    return (
        jsonify(
            {
                "ok": True,
                "elderly": elderly,
                "elders": elders,
                "max_limit": MAX_ELDERS_PER_CAREGIVER,
                "kpis": {
                    "adherence_percent": summary["adherence_percent"],
                    "taken": summary["confirmed"],
                    "remaining": summary["unconfirmed"],
                    "skipped": summary["skipped"],
                    "total_approved": summary["total"],
                    "pending_approval": summary["pending_approval"],
                    "unread_notifications": sum(1 for n in notifications if not n["is_read"]),
                    "tasks_completed": sum(1 for t in tasks if t["status"] == "completed"),
                    "tasks_total": sum(1 for t in tasks if t["status"] != "draft" and t["status"] != "cancelled"),
                    "missed_escalations": int(
                        conn.execute(
                            "SELECT COUNT(*) FROM reminder_events WHERE elderly_id = ? AND status = 'missed'",
                            (eid,),
                        ).fetchone()[0]
                    ),
                    "pending_join_requests": int(
                        conn.execute(
                            """
                            SELECT COUNT(*) FROM elder_caregivers ec
                            JOIN elderly_profiles ep ON ep.id = ec.elderly_id
                            WHERE ec.status = 'pending' AND ep.primary_caregiver_id = ?
                            """,
                            (cg_uid,),
                        ).fetchone()[0]
                    ),
                },
                "is_primary": is_primary_caregiver_for_elder(conn, cg_uid, eid),
                "analytics": analytics,
                "tasks": tasks,
                "appointments": appointments,
                "drafts": drafts,
                "notifications": notifications,
                "audit_logs": audit_logs,
                "timestamp": _now_iso(),
            }
        ),
        200,
    )


@caregiver_api_bp.post("/api/notifications/<int:notif_id>/read")
@login_required
@role_required("caregiver")
def api_mark_notification_read(notif_id: int):
    conn = get_db()
    row = conn.execute("SELECT id, elderly_id, recipient_user_id FROM notifications WHERE id = ?", (notif_id,)).fetchone()
    if row is None:
        return jsonify({"ok": False, "error": "Notification not found."}), 404
    cg_uid = int(session["user_id"])
    if int(row["recipient_user_id"]) != cg_uid and not (
        row["elderly_id"] is not None and caregiver_owns_elder(conn, cg_uid, int(row["elderly_id"]))
    ):
        return jsonify({"ok": False, "error": "Forbidden."}), 403

    now = _now_iso()
    conn.execute("UPDATE notifications SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?) WHERE id = ?", (now, notif_id))
    conn.commit()
    return jsonify({"ok": True, "notification_id": notif_id, "read_at": now}), 200
