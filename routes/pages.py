"""HTML page routes + /api/health & /api/user/language Blueprint."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, render_template, request, session

from agents.groq_client import is_configured as groq_is_configured
from database.db import get_db, get_table_row_counts
from routes.medicines_api import fetch_medicines_and_summary
from services.scheduler import is_scheduler_running
from services.auth_helpers import (
    MAX_ELDERS_PER_CAREGIVER,
    derive_friendly_name,
    get_authorized_elder_id,
    get_caregiver_elders,
    get_caregiver_row_for_user,
    get_elder_by_id,
    get_elderly_for_current_user,
    get_primary_caregiver,
    login_required,
    role_required,
)

pages_bp = Blueprint("pages", __name__)
VALID_LANGUAGES = frozenset({"english", "hindi", "hinglish"})


@pages_bp.get("/")
def index():
    return render_template("index.html")


@pages_bp.get("/elderly/dashboard")
@login_required
@role_required("elderly")
def elderly_dashboard():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    summary = {"total": 0, "unconfirmed": 0, "confirmed": 0, "skipped": 0}
    schedule_count = 0
    if elderly:
        _, summary = fetch_medicines_and_summary(conn, elderly["id"], include_pending=False)
        t_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM tasks WHERE elderly_id = ? AND status IN ('pending', 'in_progress')",
            (elderly["id"],),
        ).fetchone()["c"]
        a_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM appointments WHERE elderly_id = ? AND status IN ('scheduled', 'confirmed', 'rescheduled')",
            (elderly["id"],),
        ).fetchone()["c"]
        schedule_count = int(t_cnt or 0) + int(a_cnt or 0)
    return render_template(
        "elderly/dashboard.html",
        elderly=elderly,
        summary=summary,
        schedule_count=schedule_count,
    )


@pages_bp.get("/elderly/medicines")
@login_required
@role_required("elderly")
def elderly_medicines():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    primary_caregiver = get_primary_caregiver(conn, elderly["id"]) if elderly else None
    return render_template(
        "elderly/medicines.html",
        elderly=elderly,
        primary_caregiver=primary_caregiver,
    )


@pages_bp.get("/elderly/schedule")
@login_required
@role_required("elderly")
def elderly_schedule():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    return render_template("elderly/schedule.html", elderly=elderly)


@pages_bp.get("/elderly/emergency")
@login_required
@role_required("elderly")
def elderly_emergency():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    primary_caregiver = get_primary_caregiver(conn, elderly["id"]) if elderly else None
    full_name = elderly["full_name"] if elderly else session.get("name", "")
    lang = session.get("language_pref", "hinglish")
    return render_template(
        "elderly/emergency.html",
        elderly=elderly,
        primary_caregiver=primary_caregiver,
        friendly_name=derive_friendly_name(full_name, lang),
    )


@pages_bp.get("/elderly/talk")
@login_required
@role_required("elderly")
def elderly_talk():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    primary_caregiver = get_primary_caregiver(conn, elderly["id"]) if elderly else None
    full_name = elderly["full_name"] if elderly else session.get("name", "")
    lang = session.get("language_pref", "hinglish")
    return render_template(
        "elderly/talk.html",
        elderly=elderly,
        primary_caregiver=primary_caregiver,
        friendly_name=derive_friendly_name(full_name, lang),
        groq_configured=groq_is_configured(),
    )


CAREGIVER_SECTIONS: dict[str, dict[str, str]] = {
    "overview": {"title": "Overview", "subtitle": "Real-time summary across today's care"},
    "analytics": {"title": "Analytics", "subtitle": "Interactive 14-day & intraday trends"},
    "medicines": {"title": "Medication Schedule", "subtitle": "Approve, manage, and track daily doses"},
    "routine": {"title": "Tasks & Appointments", "subtitle": "Daily routine items & doctor visits"},
    "notifications": {"title": "Notifications", "subtitle": "Live alerts, skips & caregiver notices"},
    "emergency": {"title": "Emergency History", "subtitle": "Deterministic SOS response & audit log"},
    "audit": {"title": "Agent Audit Log", "subtitle": "Every automated & voice action logged"},
    "family": {"title": "Family & Handovers", "subtitle": "Approval-gated co-caregivers & shift handovers"},
    "reports": {"title": "Daily Care Reports", "subtitle": "Grounded AI daily summaries from real SQLite facts"},
    "access": {"title": "Elder Access & PIN", "subtitle": "Login ID, profile snapshot & PIN reset"},
}


def _render_caregiver_section(active_section: str):
    if active_section not in CAREGIVER_SECTIONS:
        active_section = "overview"
    conn = get_db()
    elders = get_caregiver_elders(conn, int(session["user_id"]))
    active_elder = None
    if elders:
        eid, err_status, _ = get_authorized_elder_id(conn, request.args.get("elderly_id"))
        if not err_status and eid is not None:
            active_elder = get_elder_by_id(conn, eid)
    caregiver = (
        get_caregiver_row_for_user(conn, int(session["user_id"]), active_elder["id"])
        if active_elder
        else None
    )
    return render_template(
        "caregiver/dashboard.html",
        elderly=active_elder,
        elders=elders,
        max_elders=MAX_ELDERS_PER_CAREGIVER,
        caregiver=caregiver,
        active_section=active_section,
        section_meta=CAREGIVER_SECTIONS[active_section],
    )


@pages_bp.get("/caregiver/dashboard")
@login_required
@role_required("caregiver")
def caregiver_dashboard():
    return _render_caregiver_section("overview")


@pages_bp.get("/caregiver/analytics")
@login_required
@role_required("caregiver")
def caregiver_analytics():
    return _render_caregiver_section("analytics")


@pages_bp.get("/caregiver/medicines")
@login_required
@role_required("caregiver")
def caregiver_medicines():
    return _render_caregiver_section("medicines")


@pages_bp.get("/caregiver/routine")
@login_required
@role_required("caregiver")
def caregiver_routine():
    return _render_caregiver_section("routine")


@pages_bp.get("/caregiver/notifications")
@login_required
@role_required("caregiver")
def caregiver_notifications():
    return _render_caregiver_section("notifications")


@pages_bp.get("/caregiver/emergency")
@login_required
@role_required("caregiver")
def caregiver_emergency():
    return _render_caregiver_section("emergency")


@pages_bp.get("/caregiver/audit")
@login_required
@role_required("caregiver")
def caregiver_audit():
    return _render_caregiver_section("audit")


@pages_bp.get("/caregiver/access")
@login_required
@role_required("caregiver")
def caregiver_access():
    return _render_caregiver_section("access")


@pages_bp.get("/caregiver/family")
@login_required
@role_required("caregiver")
def caregiver_family():
    return _render_caregiver_section("family")


@pages_bp.get("/caregiver/reports")
@login_required
@role_required("caregiver")
def caregiver_reports():
    return _render_caregiver_section("reports")


@pages_bp.get("/api/health")
def api_health():
    ist_now = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds")
    try:
        conn = get_db()
        conn.execute("SELECT 1").fetchone()
        tables = get_table_row_counts(conn)
        return (
            jsonify(
                {
                    "ok": True,
                    "status": "ok",
                    "app": "APNATVA",
                    "database": "connected",
                    "table_count": len(tables),
                    "total_rows": sum(tables.values()),
                    "scheduler_running": is_scheduler_running(),
                    "groq_configured": groq_is_configured(),
                    "timestamp_ist": ist_now,
                }
            ),
            200,
        )
    except sqlite3.Error:
        return (
            jsonify(
                {
                    "ok": False,
                    "status": "degraded",
                    "database": "error",
                    "scheduler_running": is_scheduler_running(),
                    "groq_configured": groq_is_configured(),
                    "timestamp_ist": ist_now,
                }
            ),
            503,
        )


@pages_bp.post("/api/user/language")
@login_required
def api_update_language():
    payload = request.get_json(silent=True) or {}
    lang = str(payload.get("language_pref", "")).strip().lower()
    if lang not in VALID_LANGUAGES:
        return jsonify({"ok": False, "error": "Invalid language preference."}), 400
    conn = get_db()
    conn.execute(
        "UPDATE users SET language_pref = ?, updated_at = ? WHERE id = ?",
        (lang, datetime.now().isoformat(timespec="seconds"), int(session["user_id"])),
    )
    conn.commit()
    session["language_pref"] = lang
    return jsonify({"ok": True, "language_pref": lang}), 200
