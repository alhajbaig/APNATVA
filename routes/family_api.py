"""Phase 6 REST API Blueprint — Family Access Control, Shift Handovers & Daily Reports."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, session

from agents import family_coord_agent as fca
from agents import reporting_agent as ra
from database.db import get_db
from services.auth_helpers import (
    caregiver_owns_elder,
    get_authorized_elder_id,
    login_required,
    role_required,
)

family_api_bp = Blueprint("family_api", __name__)


@family_api_bp.post("/api/family/request-join")
@login_required
@role_required("caregiver")
def api_family_request_join():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    res = fca.request_co_caregiver_access(
        conn,
        requester_user_id=int(session["user_id"]),
        requester_name=session.get("name", "Caregiver"),
        login_code=str(payload.get("login_code") or ""),
        relationship=str(payload.get("relationship") or "Family Member"),
    )
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Request failed.")}), res.get("status_code", 400)
    return jsonify(res), 200 if res.get("already_pending") else 201


@family_api_bp.get("/api/family/requests")
@login_required
@role_required("caregiver")
def api_family_list_requests():
    conn = get_db()
    data = fca.list_requests_for_caregiver(conn, int(session["user_id"]))
    return jsonify({"ok": True, **data, "incoming_count": len(data["incoming"])}), 200


@family_api_bp.post("/api/family/requests/<int:req_id>/respond")
@login_required
@role_required("caregiver")
def api_family_respond_request(req_id: int):
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    res = fca.respond_to_join_request(
        conn,
        request_id=req_id,
        responder_user_id=int(session["user_id"]),
        decision=str(payload.get("decision") or ""),
    )
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Could not update request.")}), res.get("status_code", 400)
    return jsonify(res), 200


@family_api_bp.get("/api/family/members")
@login_required
@role_required("caregiver")
def api_family_members():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": True, "members": [], "is_primary": False}), 200

    members = fca.get_care_team_for_elder(conn, eid)
    is_prim = fca.is_primary_caregiver_for_elder(conn, int(session["user_id"]), eid)
    return jsonify({"ok": True, "elderly_id": eid, "members": members, "is_primary": is_prim}), 200


@family_api_bp.post("/api/family/members/<int:membership_id>/remove")
@login_required
@role_required("caregiver")
def api_family_remove_member(membership_id: int):
    conn = get_db()
    res = fca.remove_co_caregiver(conn, membership_id=membership_id, actor_user_id=int(session["user_id"]))
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Could not remove member.")}), res.get("status_code", 400)
    return jsonify(res), 200


@family_api_bp.get("/api/family/handovers")
@login_required
@role_required("caregiver")
def api_family_list_handovers():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": True, "handovers": []}), 200
    return jsonify({"ok": True, "elderly_id": eid, "handovers": fca.list_handovers_for_elder(conn, eid)}), 200


@family_api_bp.post("/api/family/handovers")
@login_required
@role_required("caregiver")
def api_family_create_handover():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Select or register an elder first."}), 400

    raw_to = payload.get("to_caregiver_id")
    to_cg_id = int(raw_to) if raw_to not in (None, "", "all") else None
    res = fca.create_handover(
        conn,
        elderly_id=eid,
        author_user_id=int(session["user_id"]),
        author_name=session.get("name", "Caregiver"),
        summary=str(payload.get("summary") or ""),
        next_actions=payload.get("next_actions"),
        to_caregiver_id=to_cg_id,
    )
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Could not save handover.")}), res.get("status_code", 400)
    return jsonify(res), 201


@family_api_bp.post("/api/family/handovers/<int:handover_id>/acknowledge")
@login_required
@role_required("caregiver")
def api_family_ack_handover(handover_id: int):
    conn = get_db()
    res = fca.update_handover_status(conn, handover_id=handover_id, actor_user_id=int(session["user_id"]), new_status="acknowledged")
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Failed.")}), res.get("status_code", 400)
    return jsonify(res), 200


@family_api_bp.post("/api/family/handovers/<int:handover_id>/complete")
@login_required
@role_required("caregiver")
def api_family_complete_handover(handover_id: int):
    conn = get_db()
    res = fca.update_handover_status(conn, handover_id=handover_id, actor_user_id=int(session["user_id"]), new_status="completed")
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Failed.")}), res.get("status_code", 400)
    return jsonify(res), 200


@family_api_bp.post("/api/family/tasks/<int:task_id>/assign")
@login_required
@role_required("caregiver")
def api_family_assign_task(task_id: int):
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    task = conn.execute("SELECT id, elderly_id, title FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if task is None:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    eid = int(task["elderly_id"])
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden."}), 403

    raw_cg = payload.get("assigned_caregiver_id")
    cg_id = int(raw_cg) if raw_cg not in (None, "") else None
    if cg_id is not None:
        valid = conn.execute(
            """
            SELECT 1 FROM elder_caregivers
            WHERE elderly_id = ? AND caregiver_id = ? AND status = 'approved'
            LIMIT 1
            """,
            (eid, cg_id),
        ).fetchone()
        if valid is None:
            return jsonify({"ok": False, "error": "Selected caregiver is not an approved team member."}), 400

    conn.execute("UPDATE tasks SET assigned_caregiver_id = ?, updated_at = datetime('now', 'localtime') WHERE id = ?", (cg_id, task_id))
    conn.commit()
    return jsonify({"ok": True, "message": "Task assignment updated."}), 200


@family_api_bp.get("/api/reports/daily")
@login_required
@role_required("caregiver")
def api_reports_list():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": True, "reports": []}), 200
    reports = ra.list_reports_for_elder(conn, eid, limit=14)
    return jsonify({"ok": True, "elderly_id": eid, "reports": reports}), 200


@family_api_bp.post("/api/reports/generate")
@login_required
@role_required("caregiver")
def api_reports_generate():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Select or register an elder first."}), 400

    res = ra.generate_daily_report(
        conn,
        elderly_id=eid,
        generated_by_user_id=int(session["user_id"]),
        report_date=payload.get("report_date"),
    )
    return jsonify(res), 201
