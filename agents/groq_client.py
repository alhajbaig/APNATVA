"""Server-side Groq API client for APNATVA Phase 2 Voice Companion.

Handles Whisper STT transcription and fast multi-turn chat generation.
Never exposes GROQ_API_KEY to the frontend, and never raises unhandled 500s.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from config import Config

logger = logging.getLogger(__name__)

_PLACEHOLDER_KEYS = frozenset({"", "your_groq_api_key_here", "replace-me", "changeme"})
_WHISPER_HALLUCINATIONS = frozenset(
    {
        "thank you",
        "thanks for watching",
        "thank you for watching",
        "please subscribe",
        "subscribe",
        "you",
        "bye",
        "goodbye",
        "subtitles by",
        "transcribed by",
        "amara",
        "hmm",
        "hm",
        "uh",
        "uhh",
        "um",
        "umm",
        "ahh",
        "oh",
        "huh",
        "music",
        "applause",
        "laughter",
    }
)


def _is_whisper_hallucination(text: str) -> bool:
    """Reject empty, punctuation-only, or known Whisper silence hallucinations."""
    cleaned = re.sub(r"[^\w\u0900-\u097F\s]+", "", (text or "")).strip().lower()
    if len(cleaned) < 2:
        return True
    if cleaned in _WHISPER_HALLUCINATIONS:
        return True
    if cleaned.startswith("thank you for watching") or cleaned.startswith("thanks for watching"):
        return True
    return False


def get_api_key() -> str:
    """Read current Groq API key from Config (allows .env updates on restart)."""
    key = (Config.GROQ_API_KEY or "").strip()
    if key.lower() in _PLACEHOLDER_KEYS:
        return ""
    return key


def is_configured() -> bool:
    return bool(get_api_key())


def _create_client() -> tuple[Any | None, dict[str, Any] | None]:
    api_key = get_api_key()
    if not api_key:
        return None, {
            "ok": False,
            "error_code": "missing_key",
            "error": "GROQ_API_KEY is not configured in .env yet.",
        }
    try:
        from groq import Groq  # noqa: PLC0415
    except ImportError:
        return None, {
            "ok": False,
            "error_code": "missing_sdk",
            "error": "The 'groq' package is not installed. Run: pip install groq",
        }

    return Groq(api_key=api_key, timeout=20.0, max_retries=1), None


def _classify_groq_error(exc: Exception) -> dict[str, Any]:
    """Convert any Groq / network exception into a safe, structured dict."""
    exc_name = type(exc).__name__
    msg = str(exc)
    status_code = getattr(exc, "status_code", None)

    if status_code == 429 or "RateLimit" in exc_name or "rate_limit" in msg.lower():
        logger.warning("Groq rate limit hit: %s", msg)
        return {
            "ok": False,
            "error_code": "rate_limit",
            "status_code": 429,
            "error": "Groq API rate limit reached. Please wait a few seconds and try again.",
        }
    if status_code in (401, 403) or "Authentication" in exc_name:
        logger.error("Groq authentication error: %s", exc_name)
        return {
            "ok": False,
            "error_code": "auth_error",
            "status_code": 401,
            "error": "Groq API key was rejected. Please verify GROQ_API_KEY in .env.",
        }
    if "Timeout" in exc_name or "timeout" in msg.lower():
        logger.warning("Groq request timed out: %s", msg)
        return {
            "ok": False,
            "error_code": "timeout",
            "status_code": 504,
            "error": "Voice service took too long to respond. Please try again.",
        }
    logger.exception("Groq API error (%s): %s", exc_name, msg)
    return {
        "ok": False,
        "error_code": "api_error",
        "status_code": 502,
        "error": "Could not reach the voice AI right now. Please try again shortly.",
    }


def transcribe_audio(
    file_bytes: bytes,
    filename: str = "recording.webm",
    language_hint: str | None = None,
) -> dict[str, Any]:
    """Transcribe audio bytes using Groq Whisper (whisper-large-v3-turbo)."""
    if not file_bytes or len(file_bytes) < 1200:
        return {
            "ok": False,
            "error_code": "empty_audio",
            "error": "The recording was too short. Please speak clearly.",
        }

    client, err = _create_client()
    if err:
        return err

    # NEVER lock Whisper to "en" — locking forces Hindi/Hinglish speech into broken English!
    # Only pass "hi" when user explicitly requests pure Hindi; otherwise auto-detect cleanly.
    whisper_lang: str | None = None
    if language_hint and language_hint.strip().lower() == "hindi":
        whisper_lang = "hi"

    # Neutral multilingual prompt hint — zero hardcoded personal names or fake meds.
    prompt_hint = (
        "Namaste, मैंने दवाई ले ली है। Main dawai baad mein lunga. "
        "Hello, what medicine is left today? tablet, pill, walk, doctor, appointment."
    )

    try:
        kwargs: dict[str, Any] = {
            "file": (filename or "recording.webm", file_bytes),
            "model": Config.GROQ_STT_MODEL,
            "prompt": prompt_hint,
            "response_format": "verbose_json",
            "temperature": 0.0,
        }
        if whisper_lang:
            kwargs["language"] = whisper_lang

        transcription = client.audio.transcriptions.create(**kwargs)
        text = (getattr(transcription, "text", None) or "").strip()
        detected_lang = (getattr(transcription, "language", None) or "").strip().lower() or None

        # Reject segments Whisper itself marks as high-probability background noise/silence
        segments = getattr(transcription, "segments", None) or []
        if segments:
            probs = []
            for seg in segments:
                val = seg.get("no_speech_prob") if isinstance(seg, dict) else getattr(seg, "no_speech_prob", None)
                if isinstance(val, (int, float)):
                    probs.append(float(val))
            if probs and (sum(probs) / len(probs)) >= 0.72:
                return {
                    "ok": False,
                    "error_code": "empty_transcript",
                    "error": "Background noise ignored.",
                }

        if not text or _is_whisper_hallucination(text):
            return {
                "ok": False,
                "error_code": "empty_transcript",
                "error": "No clear speech detected.",
            }
        return {
            "ok": True,
            "text": text,
            "detected_language": detected_lang,
            "model": Config.GROQ_STT_MODEL,
        }
    except Exception as exc:  # noqa: BLE001
        return _classify_groq_error(exc)


def generate_reply(
    system_prompt: str,
    user_message: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Generate a concise conversational JSON reply using Groq chat completions."""
    client, err = _create_client()
    if err:
        return err

    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]

    if isinstance(history, list):
        for item in history[-6:]:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role", "")).strip().lower()
            content = str(item.get("content", "")).strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content[:600]})

    messages.append({"role": "user", "content": user_message[:800]})

    # Temperature 0.2 ensures crisp, deterministic intent & past/future tense classification.
    def _create_completion(with_json_mode: bool, with_low_reasoning: bool):
        params: dict[str, Any] = {
            "model": Config.GROQ_CHAT_MODEL,
            "messages": messages,
            "temperature": 0.2,
            "max_completion_tokens": 600,
        }
        if with_json_mode:
            params["response_format"] = {"type": "json_object"}
        if with_low_reasoning and "gpt-oss" in Config.GROQ_CHAT_MODEL.lower():
            params["reasoning_effort"] = "low"
        return client.chat.completions.create(**params)

    try:
        completion = _create_completion(with_json_mode=True, with_low_reasoning=True)
        raw_content = (completion.choices[0].message.content or "").strip()
        if not raw_content:
            completion = _create_completion(with_json_mode=False, with_low_reasoning=True)
            raw_content = (completion.choices[0].message.content or "").strip()
        return {
            "ok": True,
            "content": raw_content,
            "model": Config.GROQ_CHAT_MODEL,
        }
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        if any(k in msg for k in ("response_format", "json_object", "json_validate_failed", "reasoning_effort")):
            try:
                use_json = "response_format" not in msg and "json_object" not in msg and "json_validate_failed" not in msg
                use_reasoning = "reasoning_effort" not in msg
                completion = _create_completion(with_json_mode=use_json, with_low_reasoning=use_reasoning)
                raw_content = (completion.choices[0].message.content or "").strip()
                return {
                    "ok": True,
                    "content": raw_content,
                    "model": Config.GROQ_CHAT_MODEL,
                }
            except Exception as inner_exc:  # noqa: BLE001
                return _classify_groq_error(inner_exc)
        return _classify_groq_error(exc)
