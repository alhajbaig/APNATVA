"""Emergency Help / SOS REST API Blueprint (Phase 4 — 100% Deterministic).

Endpoints:
- POST /api/emergency/trigger            (elderly)   -> trigger_sos() with 60s dedup
- GET  /api/emergency/elder-status       (elderly)   -> elder's active alert + caregiver contact
- GET  /api/emergency/active             (caregiver) -> ALL active/ack alerts across linked elders
- GET  /api/emergency/history            (caregiver) -> chronological alert history
- POST /api/emergency/<id>/acknowledge   (caregiver) -> active -> acknowledged (ownership enforced)
- POST /api/emergency/<id>/resolve       (caregiver) -> active/ack -> resolved (ownership enforced)
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request, session

from agents import emergency_agent
from database.db import get_db
from services.auth_helpers import (
    get_elderly_for_current_user,
    login_required,
    role_required,
)

emergency_api_bp = Blueprint("emergency_api", __name__)


@emergency_api_bp.get("/api/emergency/status")
def api_emergency_status():
    return jsonify({"ok": True, "module": "emergency_api", "status": "phase_4_live"}), 200


@emergency_api_bp.post("/api/emergency/trigger")
@login_required
@role_required("elderly")
def api_emergency_trigger():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": False, "error": "No elderly profile found for your account."}), 404

    payload = request.get_json(silent=True) or {}
    source = str(payload.get("source") or "web_ui").strip().lower()
    message = str(payload.get("message") or "Emergency help requested").strip()
    severity = str(payload.get("severity") or "critical").strip().lower()

    res = emergency_agent.trigger_sos(
        conn,
        int(elderly["id"]),
        source=source,
        message=message,
        severity=severity,
    )
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Could not save SOS alert.")}), res.get("status_code", 500)

    return (
        jsonify(
            {
                "ok": True,
                "deduplicated": bool(res.get("deduplicated", False)),
                "alert": res["alert"],
            }
        ),
        200 if res.get("deduplicated") else 201,
    )


@emergency_api_bp.get("/api/emergency/elder-status")
@login_required
@role_required("elderly")
def api_emergency_elder_status():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": False, "error": "No elderly profile found."}), 404

    status_data = emergency_agent.get_alert_status_for_elder(conn, int(elderly["id"]))
    return jsonify({"ok": True, **status_data}), 200


@emergency_api_bp.get("/api/emergency/active")
@login_required
@role_required("caregiver")
def api_emergency_active():
    conn = get_db()
    alerts = emergency_agent.get_active_alerts_for_caregiver(conn, int(session["user_id"]))
    return (
        jsonify(
            {
                "ok": True,
                "alerts": alerts,
                "active_count": sum(1 for a in alerts if a["status"] == "active"),
                "acknowledged_count": sum(1 for a in alerts if a["status"] == "acknowledged"),
            }
        ),
        200,
    )


@emergency_api_bp.get("/api/emergency/history")
@login_required
@role_required("caregiver")
def api_emergency_history():
    conn = get_db()
    raw_limit = request.args.get("limit", "50")
    try:
        limit = int(raw_limit)
    except ValueError:
        limit = 50
    history = emergency_agent.get_alert_history_for_caregiver(conn, int(session["user_id"]), limit=limit)
    return jsonify({"ok": True, "history": history, "count": len(history)}), 200


@emergency_api_bp.post("/api/emergency/<int:alert_id>/acknowledge")
@login_required
@role_required("caregiver")
def api_emergency_acknowledge(alert_id: int):
    conn = get_db()
    res = emergency_agent.acknowledge_alert(conn, alert_id, int(session["user_id"]))
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Could not acknowledge alert.")}), res.get("status_code", 500)
    return jsonify({"ok": True, "idempotent": bool(res.get("idempotent", False)), "alert": res["alert"]}), 200


@emergency_api_bp.post("/api/emergency/<int:alert_id>/resolve")
@login_required
@role_required("caregiver")
def api_emergency_resolve(alert_id: int):
    payload = request.get_json(silent=True) or {}
    note = str(payload.get("note") or "").strip() or None
    conn = get_db()
    res = emergency_agent.resolve_alert(conn, alert_id, int(session["user_id"]), note=note)
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Could not resolve alert.")}), res.get("status_code", 500)
    return jsonify({"ok": True, "idempotent": bool(res.get("idempotent", False)), "alert": res["alert"]}), 200
