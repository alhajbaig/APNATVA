"""Voice Companion REST API Blueprint (/api/talk/*)."""

from __future__ import annotations

from datetime import datetime

from flask import Blueprint, jsonify, request, session

from agents.groq_client import transcribe_audio
from agents.orchestrator import build_time_greeting, run_voice_turn
from agents.voice_companion_agent import build_silence_checkin
from database.db import get_db
from routes.medicines_api import fetch_medicines_and_summary
from routes.saathi_api import set_latest_voice_text
from services.auth_helpers import (
    derive_friendly_name,
    get_elderly_for_current_user,
    login_required,
    role_required,
)

talk_api_bp = Blueprint("talk_api", __name__)
VALID_LANGUAGES = frozenset({"english", "hindi", "hinglish"})


@talk_api_bp.get("/api/talk/greeting")
@login_required
@role_required("elderly")
def api_talk_greeting():
    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    req_lang = (request.args.get("lang") or "").strip().lower()
    lang = req_lang if req_lang in VALID_LANGUAGES else session.get("language_pref", "hinglish")
    full_name = elderly["full_name"] if elderly else session.get("name", "")
    friendly_name = derive_friendly_name(full_name, lang)

    remaining, total = 0, 0
    if elderly:
        _, summary = fetch_medicines_and_summary(conn, elderly["id"], include_pending=False)
        remaining, total = summary["unconfirmed"], summary["total"]

    greeting = build_time_greeting(friendly_name, lang, remaining, total)
    if elderly and greeting.get("reply"):
        set_latest_voice_text(int(elderly["id"]), greeting["reply"])
    return jsonify({"ok": True, **greeting, "timestamp": datetime.now().isoformat(timespec="seconds")}), 200


@talk_api_bp.post("/api/talk/transcribe")
@login_required
@role_required("elderly")
def api_talk_transcribe():
    audio_file = request.files.get("audio")
    if audio_file is None:
        return jsonify({"ok": False, "error": "No audio file uploaded."}), 400
    file_bytes = audio_file.read()
    if len(file_bytes) > 12 * 1024 * 1024:
        return jsonify({"ok": False, "error": "Audio recording is too large."}), 413

    lang_hint = (request.form.get("language") or session.get("language_pref") or "hinglish").strip().lower()
    result = transcribe_audio(
        file_bytes=file_bytes,
        filename=audio_file.filename or "recording.webm",
        language_hint=lang_hint,
    )
    if not result.get("ok"):
        code = result.get("status_code") or 503
        return jsonify(result), code if code in (400, 401, 429, 502, 503, 504) else 503
    return jsonify(
        {
            "ok": True,
            "text": result["text"],
            "detected_language": result.get("detected_language"),
            "model": result.get("model"),
        }
    ), 200


@talk_api_bp.post("/api/talk/chat")
@login_required
@role_required("elderly")
def api_talk_chat():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Request body must be valid JSON."}), 400

    req_lang = str(payload.get("language") or "").strip().lower()
    lang = req_lang if req_lang in VALID_LANGUAGES else session.get("language_pref", "hinglish")

    conn = get_db()
    elderly = get_elderly_for_current_user(conn)
    if elderly is None:
        return jsonify({"ok": False, "error": "No elderly profile found."}), 404

    # Internal 2-second silence check-in / gentle pause goodbye (never mutates DB)
    if payload.get("internal_event") == "silence_nudge":
        nudge_number = int(payload.get("nudge_number") or 1)
        friendly_name = derive_friendly_name(elderly["full_name"], lang)
        checkin = build_silence_checkin(friendly_name, lang, nudge_number=nudge_number)
        if checkin.get("reply"):
            set_latest_voice_text(int(elderly["id"]), checkin["reply"])
        return jsonify({"ok": True, **checkin}), 200

    user_message = str(payload.get("message") or "").strip()
    if not user_message:
        return jsonify({"ok": False, "error": "Please say or type a message first."}), 400

    detected_lang = str(payload.get("detected_language") or "").strip().lower() or None
    history = payload.get("history") if isinstance(payload.get("history"), list) else []

    result = run_voice_turn(
        conn,
        elderly_id=elderly["id"],
        full_name=elderly["full_name"],
        user_message=user_message[:800],
        language_pref=lang,
        detected_language=detected_lang,
        history=history[-8:],
    )
    if result.get("ok") and result.get("reply"):
        set_latest_voice_text(int(elderly["id"]), result["reply"])
    return jsonify(result), 200
