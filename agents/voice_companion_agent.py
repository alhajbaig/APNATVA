"""Agent 1 (ACTIVE) — Voice Companion Agent (LLM-powered via Groq).

Responsible for warm, multilingual conversational replies spoken aloud to
the elder using live SQLite context, centralized safety guardrails, dynamic
language mirroring, and strict past/future JSON intent classification.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from agents import groq_client
from agents.prompts import TO_SHORT_LANG, build_voice_companion_prompt

IST = ZoneInfo("Asia/Kolkata")
VOICE_AGENT_NAME = "Voice Companion Agent"

_MARKDOWN_STRIP_RE = re.compile(r"[*_`~#>]+")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def clean_spoken_text(text: str) -> str:
    """Strip markdown and emoji so browser TTS reads warmly and naturally."""
    cleaned = _MARKDOWN_STRIP_RE.sub("", text or "")
    cleaned = cleaned.replace("\n", " ").replace("•", " ")
    cleaned = re.sub(r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF]+", "", cleaned)
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def build_time_greeting(
    friendly_name: str,
    language_pref: str,
    remaining_count: int,
    total_count: int,
) -> dict[str, Any]:
    """Instant IST time-of-day warm greeting using the elder's real name."""
    hour = datetime.now(IST).hour
    lang = language_pref if language_pref in {"english", "hindi", "hinglish"} else "hinglish"

    if 5 <= hour < 12:
        p_en, p_hi, p_hl = "Good morning", "सुप्रभात", "Good morning"
    elif 12 <= hour < 17:
        p_en, p_hi, p_hl = "Good afternoon", "नमस्ते", "Good afternoon"
    elif 17 <= hour < 21:
        p_en, p_hi, p_hl = "Good evening", "शुभ संध्या", "Good evening"
    else:
        p_en, p_hi, p_hl = "Good evening", "शुभ रात्रि", "Good night"

    if total_count == 0:
        line_en = "how are you doing today? I'm right here if you'd like to talk."
        line_hi = "आप कैसे हैं? आज कुछ बात करनी हो या मदद चाहिए तो बताइए।"
        line_hl = "kaise hain aap? Koi baat karni ho ya kuch chahiye to bataiye."
    elif remaining_count == 1:
        line_en = "how are you feeling? Just one medicine is still left for today."
        line_hi = "आप कैसे हैं? आज आपकी बस एक दवाई बाकी है।"
        line_hl = "kaise hain aap? Aapki ek dawai abhi baaki hai."
    elif remaining_count > 1:
        line_en = f"how are you feeling? You still have {remaining_count} medicines left today."
        line_hi = f"आप कैसे हैं? आज आपकी {remaining_count} दवाइयाँ बाकी हैं।"
        line_hl = f"kaise hain aap? Aapki {remaining_count} dawaiyaan abhi baaki hain."
    else:
        line_en = "how are you feeling? All of today's medicines are already done."
        line_hi = "आप कैसे हैं? आज की सभी दवाइयाँ पूरी हो चुकी हैं।"
        line_hl = "kaise hain aap? Aaj ki saari dawaiyaan ho chuki hain."

    reply = {
        "english": f"{p_en} {friendly_name}, {line_en}",
        "hindi": f"{p_hi} {friendly_name}, {line_hi}",
        "hinglish": f"{p_hl} {friendly_name}, {line_hl}",
    }[lang]

    return {
        "reply": reply,
        "reply_language": TO_SHORT_LANG.get(lang, "hinglish"),
        "intent": "casual_chat",
        "suggested_action": "open_medicines" if remaining_count > 0 else None,
        "friendly_name": friendly_name,
        "remaining_count": remaining_count,
        "total_count": total_count,
        "language_pref": lang,
        "groq_configured": groq_client.is_configured(),
    }


def build_silence_checkin(
    friendly_name: str,
    language_pref: str,
    nudge_number: int = 1,
) -> dict[str, Any]:
    """Warm, non-spammy check-in replies for consecutive 2s silence timeouts.

    nudge_number:
      1 -> gentle first check-in
      2 -> warm second check-in
      >=3 -> gracious goodbye and pause (should_pause=True)
    """
    lang = language_pref if language_pref in {"english", "hindi", "hinglish"} else "hinglish"
    n = int(nudge_number or 1)

    if n <= 1:
        reply = {
            "english": f"{friendly_name}, are you still there? Is there anything you need or want to talk about?",
            "hindi": f"{friendly_name}, आप सुन रहे हैं? कुछ चाहिए या कोई बात करनी है?",
            "hinglish": f"{friendly_name}, aap sun rahe hain? Kuch chahiye ya koi baat karni hai?",
        }[lang]
        should_pause = False
    elif n == 2:
        reply = {
            "english": f"I'm right here with you, {friendly_name}. Take your time and speak whenever you're ready.",
            "hindi": f"मैं यहीं हूँ {friendly_name}, आराम से बताइए जब भी आप बोलना चाहें।",
            "hinglish": f"Main yahin hoon {friendly_name}, aaram se boliye agar kuch kehna ho.",
        }[lang]
        should_pause = False
    else:
        reply = {
            "english": f"Alright {friendly_name}, whenever you feel like talking, just call me.",
            "hindi": f"ठीक है {friendly_name}, जब भी बात करनी हो मुझे बुला लेना।",
            "hinglish": f"Theek hai {friendly_name}, jab baat karni ho tab mujhe bula lena.",
        }[lang]
        should_pause = True

    return {
        "reply": reply,
        "reply_language": TO_SHORT_LANG.get(lang, "hinglish"),
        "intent": "silence_checkin",
        "action_performed": None,
        "suggested_action": None,
        "friendly_name": friendly_name,
        "response_lang": lang,
        "nudge_number": n,
        "should_pause": should_pause,
        "timestamp": datetime.now(IST).isoformat(timespec="seconds"),
    }


def _parse_json_response(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", raw or "", flags=re.DOTALL)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {"reply": (raw or "").strip(), "intent": "casual_chat", "is_past_completed_action": False}


def respond(
    *,
    friendly_name: str,
    full_name: str,
    language_pref: str,
    context: dict[str, Any],
    user_message: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Generate a grounded conversational reply and strict JSON intent via Groq."""
    prompt = build_voice_companion_prompt(
        friendly_name=friendly_name,
        full_name=full_name,
        language_pref=language_pref,
        context=context,
    )
    groq_res = groq_client.generate_reply(prompt, user_message, history=history)
    if groq_res.get("ok"):
        parsed = _parse_json_response(groq_res["content"])
        raw_reply_lang = str(parsed.get("reply_language") or "").strip().lower()
        if raw_reply_lang not in {"hi", "hinglish", "en"}:
            raw_reply_lang = TO_SHORT_LANG.get(language_pref, "hinglish")
        return {
            "ok": True,
            "reply": clean_spoken_text(str(parsed.get("reply") or "")),
            "reply_language": raw_reply_lang,
            "intent": str(parsed.get("intent") or "casual_chat").strip().lower(),
            "medicine_hint": parsed.get("medicine_hint"),
            "task_hint": parsed.get("task_hint"),
            "is_past_completed_action": parsed.get("is_past_completed_action") is True,
            "model": groq_res.get("model", "groq"),
            "fallback": False,
        }

    return {
        "ok": False,
        "error_code": groq_res.get("error_code", "api_error"),
        "error": groq_res.get("error"),
        "model": "local-fallback",
        "fallback": True,
    }
