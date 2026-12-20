"""Isolated Endpoint for Hey Saathi 2-Attempt No-Response Safety Escalation.

Reuses the exact existing deterministic emergency_agent.trigger_sos() helper so:
- Caregiver Dashboard immediately receives the urgent red SOS overlay & notification
- ESP32 SAATHI node automatically picks up mode='sos' on its next poll
- Zero DB schema changes, zero edits to routes/emergency_api.py or saathi_api.py
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request, session

from agents import emergency_agent
from database.db import get_db
from services.auth_helpers import (
    get_elder_by_id,
    get_elderly_for_current_user,
    login_required,
    role_required,
)

wake_alert_bp = Blueprint("wake_alert", __name__)


@wake_alert_bp.post("/api/elderly/no_response_alert")
@login_required
@role_required("elderly")
def api_elderly_no_response_alert():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": False, "error": "No elderly profile found."}), 404

    elderly_id = int(elderly["id"])
    elder_row = get_elder_by_id(conn, elderly_id) or {}
    elder_name = elder_row.get("display_name") or elder_row.get("full_name") or session.get("name") or "Elder"
    reason = str(
        payload.get("reason")
        or "No response after 2 voice check-in attempts (Hey Saathi safety check)"
    ).strip()[:220]

    alert_message = f"Urgent: {elder_name} did not respond to Hey Saathi check-in. {reason}"
    result = emergency_agent.trigger_sos(
        conn,
        elderly_id,
        source="voice",
        message=alert_message,
        severity="critical",
    )
    if not result.get("ok"):
        return jsonify(result), 500

    return (
        jsonify(
            {
                "ok": True,
                "elderly_id": elderly_id,
                "elder_name": elder_name,
                "alert": result.get("alert"),
                "deduplicated": bool(result.get("deduplicated")),
                "message": alert_message,
            }
        ),
        201 if not result.get("deduplicated") else 200,
    )
