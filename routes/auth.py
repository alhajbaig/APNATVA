"""Authentication & One-Time Family Onboarding Blueprint.

- Elderly self-signup is DISABLED: caregivers create elderly accounts via the
  4-Step One-Time Family Setup Wizard (/auth/caregiver/signup + POST /api/caregiver/onboarding).
- Elderly users log in cleanly with their unique Login ID (APN-XXXX) or email + PIN/password.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from database.db import get_db
from services.audit_logger import log_agent_action
from services.auth_helpers import (
    generate_unique_login_code,
    generate_unique_numeric_pin,
    get_caregiver_elders,
    get_elder_by_id,
    is_pin_unique_among_elders,
    is_valid_elder_pin,
    set_user_session,
    short_name,
)

auth_bp = Blueprint("auth", __name__)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TIME_24H_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
VALID_LANGUAGES = frozenset({"english", "hindi", "hinglish"})


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _format_time_label(time_24h: str) -> str:
    return datetime.strptime(time_24h, "%H:%M").strftime("%I:%M %p")


@auth_bp.route("/auth/elderly/login", methods=["GET", "POST"])
def elderly_login():
    if session.get("user_id") and session.get("role") == "elderly":
        return redirect(url_for("pages.elderly_dashboard"))

    error: str | None = None
    email_val = ""

    if request.method == "POST":
        wants_json = request.is_json or request.headers.get("Accept", "").startswith("application/json")
        payload = request.get_json(silent=True) if request.is_json else None
        if isinstance(payload, dict):
            identifier = str(payload.get("identifier") or payload.get("email") or "").strip()
            password = str(payload.get("password") or payload.get("pin") or "")
        else:
            identifier = (request.form.get("email") or request.form.get("identifier") or "").strip()
            password = request.form.get("password") or ""
        email_val = identifier

        if not identifier or not password:
            error = "Please enter your Login ID (e.g. APN-XXXX) and your 4-digit PIN."
        else:
            conn = get_db()
            user = conn.execute(
                """
                SELECT * FROM users
                WHERE role = 'elderly' AND is_active = 1
                  AND (LOWER(email) = LOWER(?) OR LOWER(login_code) = LOWER(?))
                LIMIT 1
                """,
                (identifier, identifier),
            ).fetchone()
            if user is None or not check_password_hash(user["password_hash"], password):
                error = "Login ID or PIN did not match. Ask your caregiver if you need a PIN reset."
            else:
                ep = conn.execute(
                    "SELECT id FROM elderly_profiles WHERE user_id = ? LIMIT 1",
                    (int(user["id"]),),
                ).fetchone()
                set_user_session(user, elderly_id=int(ep["id"]) if ep else None)
                dest = url_for("pages.elderly_dashboard")
                if wants_json:
                    return jsonify({"ok": True, "redirect_url": dest}), 200
                return redirect(dest)

        if wants_json:
            return jsonify({"ok": False, "error": error}), 401

    return render_template("auth/elderly_auth.html", error=error, email_val=email_val)


@auth_bp.route("/auth/elderly/signup", methods=["GET", "POST"])
def elderly_signup():
    """Elderly self-signup is disabled — caregivers set up family accounts."""
    flash("Your family caregiver sets up your account for you.", "info")
    return redirect(url_for("auth.elderly_login"))


@auth_bp.route("/auth/caregiver/login", methods=["GET", "POST"])
def caregiver_login():
    if session.get("user_id") and session.get("role") == "caregiver":
        return redirect(url_for("pages.caregiver_dashboard"))

    error: str | None = None
    email_val = ""

    if request.method == "POST":
        email_val = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""

        if not email_val or not password:
            error = "Please enter both email and password."
        else:
            conn = get_db()
            user = conn.execute(
                "SELECT * FROM users WHERE LOWER(email) = LOWER(?) AND role = 'caregiver' AND is_active = 1",
                (email_val,),
            ).fetchone()
            if user is None or not check_password_hash(user["password_hash"], password):
                error = "Invalid caregiver email or password."
            else:
                set_user_session(user)
                elders = get_caregiver_elders(conn, int(user["id"]))
                if elders:
                    session["active_elderly_id"] = elders[0]["id"]
                return redirect(url_for("pages.caregiver_dashboard"))

    return render_template("auth/caregiver_auth.html", mode="login", error=error, email_val=email_val)


@auth_bp.get("/auth/caregiver/signup")
def caregiver_signup():
    if session.get("user_id") and session.get("role") == "caregiver":
        return redirect(url_for("pages.caregiver_dashboard"))
    return render_template("auth/caregiver_auth.html", mode="signup", error=None)


VALID_BLOOD_GROUPS = frozenset({"A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"})
LANG_ALIAS = {"en": "english", "hi": "hindi", "english": "english", "hindi": "hindi", "hinglish": "hinglish"}


def _clean_10_digits(raw: str | None) -> str:
    return re.sub(r"\D+", "", str(raw or ""))


def _validate_onboarding_payload(payload: dict) -> tuple[dict | None, dict[str, str]]:
    errors: dict[str, str] = {}
    cg = payload.get("caregiver") or {}
    el = payload.get("elder") or {}
    meds = payload.get("medicines") or []
    tasks = payload.get("tasks") or []

    cg_name = str(cg.get("full_name") or "").strip()
    cg_email = str(cg.get("email") or "").strip().lower()
    cg_pass = str(cg.get("password") or "")
    cg_rel = str(cg.get("relationship") or "").strip()
    cg_phone = _clean_10_digits(cg.get("phone"))

    if len(cg_name) < 2:
        errors["cgName"] = "Full name must be at least 2 characters."
    if not EMAIL_RE.match(cg_email):
        errors["cgEmail"] = "Enter a valid email address."
    if len(cg_pass) < 6:
        errors["cgPassword"] = "Password must be at least 6 characters."
    if not cg_rel:
        errors["cgRel"] = "Relationship is required."
    if len(cg_phone) != 10:
        errors["cgPhone"] = "Enter a valid 10-digit phone number."

    el_name = str(el.get("full_name") or "").strip()
    el_nick = str(el.get("display_name") or "").strip() or short_name(el_name)
    raw_age = str(el.get("age") if el.get("age") is not None else "").strip()
    el_blood = str(el.get("blood_group") or "").strip().upper()
    raw_lang = str(el.get("language_pref") or "").strip().lower()
    el_lang = LANG_ALIAS.get(raw_lang, "")
    el_emergency = _clean_10_digits(el.get("emergency_contact_phone"))
    el_medical = str(el.get("medical_conditions") or "").strip() or None
    el_pin = str(el.get("pin") or "").strip()

    if len(el_name) < 2:
        errors["elName"] = "Elder's full name must be at least 2 characters."
    el_age = None
    try:
        el_age = int(raw_age)
        if not (40 <= el_age <= 120):
            raise ValueError()
    except ValueError:
        errors["elAge"] = "Age must be a whole number between 40 and 120."
    if el_blood not in VALID_BLOOD_GROUPS:
        errors["elBlood"] = "Select a valid blood group."
    if not el_lang:
        errors["elLang"] = "Select a valid language preference."
    if len(el_emergency) != 10:
        errors["elEmergency"] = "Enter a valid 10-digit emergency number."
    if el_pin and not is_valid_elder_pin(el_pin):
        errors["elPin"] = "PIN must be exactly 4 digits (0–9)."

    clean_meds = []
    if not isinstance(meds, list) or len(meds) == 0:
        errors["medicines"] = "Add at least 1 complete medicine."
    else:
        for i, m in enumerate(meds):
            if not isinstance(m, dict):
                continue
            m_name = str(m.get("medication_name") or "").strip()
            m_dosage = str(m.get("dosage") or "").strip()
            m_time = str(m.get("scheduled_time") or "").strip()
            m_inst = str(m.get("instructions") or "").strip()
            if not (m_name and m_dosage and TIME_24H_RE.match(m_time) and m_inst):
                errors[f"med_{i}"] = "Every medicine row must include Name, Dosage, Time, and Instructions."
            else:
                clean_meds.append({
                    "medication_name": m_name,
                    "dosage": m_dosage,
                    "scheduled_time": m_time,
                    "instructions": m_inst,
                    "purpose": str(m.get("purpose") or "Daily Care").strip(),
                })
        if not clean_meds and "medicines" not in errors:
            errors["medicines"] = "Add at least 1 complete medicine."

    clean_tasks = []
    if isinstance(tasks, list):
        for i, t in enumerate(tasks):
            if not isinstance(t, dict):
                continue
            t_title = str(t.get("title") or "").strip()
            t_time = str(t.get("scheduled_time") or "").strip()
            t_notes = str(t.get("notes") or "").strip() or None
            if not t_title and not t_time and not t_notes:
                continue
            if not t_title or not TIME_24H_RE.match(t_time):
                errors[f"task_{i}"] = "Added task rows must include both Title and Scheduled Time."
            else:
                clean_tasks.append({"title": t_title, "scheduled_time": t_time, "notes": t_notes})

    if errors:
        return None, errors

    return {
        "caregiver": {"full_name": cg_name, "email": cg_email, "password": cg_pass, "relationship": cg_rel, "phone": cg_phone},
        "elder": {
            "full_name": el_name, "display_name": el_nick, "age": el_age,
            "blood_group": el_blood, "language_pref": el_lang,
            "emergency_contact_phone": el_emergency, "medical_conditions": el_medical,
            "pin": el_pin,
        },
        "medicines": clean_meds,
        "tasks": clean_tasks,
    }, {}


@auth_bp.post("/api/caregiver/onboarding")
def api_caregiver_onboarding():
    """Atomic 4-Step One-Time Family Setup Wizard with strict server-side validation."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Request body must be valid JSON."}), 400

    cleaned, field_errors = _validate_onboarding_payload(payload)
    if field_errors or cleaned is None:
        first_msg = next(iter(field_errors.values()))
        return jsonify({"ok": False, "error": first_msg, "field_errors": field_errors}), 400

    cg_name = cleaned["caregiver"]["full_name"]
    cg_email = cleaned["caregiver"]["email"]
    cg_pass = cleaned["caregiver"]["password"]
    cg_rel = cleaned["caregiver"]["relationship"]
    cg_phone = cleaned["caregiver"]["phone"]

    el_name = cleaned["elder"]["full_name"]
    el_nick = cleaned["elder"]["display_name"]
    el_lang = cleaned["elder"]["language_pref"]
    el_blood = cleaned["elder"]["blood_group"]
    el_emergency = cleaned["elder"]["emergency_contact_phone"]
    el_medical = cleaned["elder"]["medical_conditions"]
    el_age = cleaned["elder"]["age"]
    temp_password = cleaned["elder"]["pin"]
    meds = cleaned["medicines"]
    tasks = cleaned["tasks"]

    conn = get_db()
    if conn.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (cg_email,)).fetchone():
        return jsonify({"ok": False, "error": "An account with this caregiver email already exists."}), 409

    if temp_password:
        if not is_pin_unique_among_elders(conn, temp_password):
            return jsonify({"ok": False, "error": "That 4-digit PIN is already in use. Leave blank to auto-generate a unique PIN.", "field_errors": {"elPin": "Choose a different 4-digit numeric PIN."}}), 409
    else:
        temp_password = generate_unique_numeric_pin(conn)

    login_code = generate_unique_login_code(conn)
    elder_email = f"{login_code.lower()}@apnatva.local"
    now = _now_iso()
    today_str = datetime.now().strftime("%Y-%m-%d")

    try:
        conn.execute("BEGIN")
        # 1. Create Caregiver User
        cg_cur = conn.execute(
            """
            INSERT INTO users (full_name, email, password_hash, phone, role, language_pref, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'caregiver', 'english', 1, ?, ?)
            """,
            (cg_name, cg_email, generate_password_hash(cg_pass), cg_phone, now, now),
        )
        cg_user_id = int(cg_cur.lastrowid)

        # 2. Create Elderly User with memorable APN-XXXX login code
        el_full = f"{el_name} ({el_nick})" if el_nick.lower() not in el_name.lower() else el_name
        el_cur = conn.execute(
            """
            INSERT INTO users (full_name, email, login_code, password_hash, phone, role, language_pref, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'elderly', ?, 1, ?, ?)
            """,
            (el_full, elder_email, login_code, generate_password_hash(temp_password), el_emergency, el_lang, now, now),
        )
        el_user_id = int(el_cur.lastrowid)

        # 3. Create Elderly Profile linked to Caregiver
        ep_cur = conn.execute(
            """
            INSERT INTO elderly_profiles (
                user_id, primary_caregiver_id, display_name, age, blood_group,
                medical_conditions, emergency_contact_phone, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (el_user_id, cg_user_id, el_nick, el_age, el_blood, el_medical, el_emergency, now, now),
        )
        elderly_id = int(ep_cur.lastrowid)

        # 4. Link Caregiver & Elder
        link_cur = conn.execute(
            """
            INSERT INTO caregivers (user_id, elderly_id, relationship, is_primary, can_approve_meds, availability_status, created_at, updated_at)
            VALUES (?, ?, ?, 1, 1, 'available', ?, ?)
            """,
            (cg_user_id, elderly_id, cg_rel, now, now),
        )
        caregiver_link_id = int(link_cur.lastrowid)
        conn.execute(
            """
            INSERT OR IGNORE INTO elder_caregivers (elderly_id, caregiver_id, role, status, requested_at, responded_at, responded_by)
            VALUES (?, ?, 'primary', 'approved', ?, ?, ?)
            """,
            (elderly_id, caregiver_link_id, now, now, cg_user_id),
        )

        # 5. Initial Approved Medicines
        meds_count = 0
        for m in meds:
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
                    elderly_id, caregiver_link_id, m_name,
                    str(m.get("dosage") or "1 tablet").strip(),
                    str(m.get("purpose") or "Daily Care").strip(),
                    m_time, _format_time_label(m_time),
                    m_inst, m_inst, m_inst, now, now,
                ),
            )
            meds_count += 1

        # 6. Initial Daily Routine Tasks
        tasks_count = 0
        for t in tasks:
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
                (elderly_id, caregiver_link_id, t_title, str(t.get("notes") or "").strip() or None, due_at, now, now),
            )
            tasks_count += 1

        # 7. Audit Log
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name="Family Coordination Agent",
            action_type="family_onboarded",
            summary=f"[{el_nick}] Family setup completed by {cg_name}. Created {login_code}, {meds_count} medicine(s), {tasks_count} task(s).",
            related_table="elderly_profiles",
            related_record_id=elderly_id,
            metadata={"login_code": login_code, "medicines": meds_count, "tasks": tasks_count},
            created_at=now,
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Database error during setup: {exc}"}), 500

    # Log the newly onboarded caregiver in immediately
    cg_row = conn.execute("SELECT * FROM users WHERE id = ?", (cg_user_id,)).fetchone()
    set_user_session(cg_row)
    session["active_elderly_id"] = elderly_id

    return (
        jsonify(
            {
                "ok": True,
                "message": "Family Account Ready!",
                "login_code": login_code,
                "temp_password": temp_password,
                "elder": get_elder_by_id(conn, elderly_id),
                "redirect_url": url_for("pages.caregiver_dashboard"),
            }
        ),
        201,
    )


@auth_bp.post("/api/caregiver/signup-standalone")
def api_caregiver_signup_standalone():
    """Phase 6: Standalone Caregiver-Only signup (no elder required).

    Lets family members sign up first and immediately request to join an
    existing elder via APN-XXXX (approval-gated) or register an elder later.
    """
    payload = request.get_json(silent=True) or {}
    cg_name = str(payload.get("full_name") or "").strip()
    cg_email = str(payload.get("email") or "").strip().lower()
    cg_pass = str(payload.get("password") or "")
    cg_phone = _clean_10_digits(payload.get("phone"))

    if len(cg_name) < 2:
        return jsonify({"ok": False, "error": "Full name must be at least 2 characters."}), 400
    if not EMAIL_RE.match(cg_email):
        return jsonify({"ok": False, "error": "Enter a valid email address."}), 400
    if len(cg_pass) < 6:
        return jsonify({"ok": False, "error": "Password must be at least 6 characters."}), 400
    if len(cg_phone) != 10:
        return jsonify({"ok": False, "error": "Enter a valid 10-digit phone number."}), 400

    conn = get_db()
    if conn.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (cg_email,)).fetchone():
        return jsonify({"ok": False, "error": "An account with this email already exists."}), 409

    now = _now_iso()
    try:
        cur = conn.execute(
            """
            INSERT INTO users (full_name, email, password_hash, phone, role, language_pref, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'caregiver', 'english', 1, ?, ?)
            """,
            (cg_name, cg_email, generate_password_hash(cg_pass), cg_phone, now, now),
        )
        cg_user_id = int(cur.lastrowid)
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Database error: {exc}"}), 500

    cg_row = conn.execute("SELECT * FROM users WHERE id = ?", (cg_user_id,)).fetchone()
    set_user_session(cg_row)
    return jsonify({"ok": True, "message": "Caregiver account created!", "redirect_url": url_for("pages.caregiver_family")}), 201


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    session.clear()
    flash("You have been signed out safely.", "info")
    return redirect(url_for("pages.index"))
