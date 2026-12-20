"""Centralized system prompts, dynamic language mirroring, and safety guardrails."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

_DEVA_RE = re.compile(r"[\u0900-\u097F]")
_URDU_RE = re.compile(r"[\u0600-\u06FF]")
_HINGLISH_MARKERS = frozenset(
    {
        "mai", "maine", "main", "mera", "meri", "mere", "aap", "aapka", "aapki", "aapke",
        "mujhe", "hum", "hamara", "kya", "kab", "kaise", "kaisi", "kaun", "kaunsi",
        "kahan", "kyun", "nahi", "nahin", "haan", "ha", "ji", "dawai", "dava", "goli",
        "khana", "khani", "khayi", "khai", "subah", "dopahar", "shaam", "raat", "aaj",
        "kal", "baje", "abhi", "baad", "pehle", "le", "li", "liya", "liye", "leli",
        "leliya", "kha", "khali", "lunga", "lungi", "lenge", "loonga", "loongi",
        "khaunga", "khaungi", "karunga", "karungi", "kar", "karo", "karenge", "karli",
        "ho", "gaya", "gayi", "hain", "hai", "tha", "thi", "batao", "bataiye",
        "chahiye", "theek", "thik", "achha", "accha", "bahut", "namaste", "dhanyawad",
        "shukriya", "paas", "jaana", "jana", "yaad", "dila", "neend", "dard", "bukhar",
        "chakkar", "chakar", "thakan", "tabiyat", "paani", "chai", "doodh", "raha",
        "rahi", "wali", "wala", "aur", "par", "mein", "min", "der", "thodi", "ghante",
        "se", "ko", "ke", "ka", "ki", "bhej", "karna", "suno", "badiya", "badhiya",
        "sab", "koi", "baaki", "baki", "agli",
    }
)

# Short canonical code mapping: internal 'english'/'hindi'/'hinglish' <-> API 'en'/'hi'/'hinglish'
TO_SHORT_LANG: dict[str, str] = {"english": "en", "hindi": "hi", "hinglish": "hinglish", "en": "en", "hi": "hi"}
TO_INTERNAL_LANG: dict[str, str] = {"en": "english", "hi": "hindi", "english": "english", "hindi": "hindi", "hinglish": "hinglish"}


def detect_spoken_language(
    user_message: str,
    *,
    whisper_lang: str | None = None,
    fallback_lang: str = "hinglish",
) -> str:
    """Detect the language the user actually SPOKE so APNATVA always mirrors it.

    Returns 'hindi' (Devanagari), 'hinglish' (Romanized Hindi/mixed), or 'english'.
    """
    text = (user_message or "").strip()
    if _DEVA_RE.search(text):
        return "hindi"

    words = re.findall(r"[a-zA-Z]+", text.lower())
    hinglish_hits = sum(1 for w in words if w in _HINGLISH_MARKERS)
    if hinglish_hits >= 1 and (len(words) <= 5 or hinglish_hits / max(len(words), 1) >= 0.14):
        return "hinglish"

    wl = (whisper_lang or "").strip().lower()
    if wl in {"hi", "hindi"}:
        if _DEVA_RE.search(text) or _URDU_RE.search(text):
            return "hindi"
        return "hinglish" if words else "hindi"
    if wl in {"ur", "urdu"}:
        return "hindi"
    if wl in {"en", "english"}:
        return "english"

    if words:
        return "english"
    return TO_INTERNAL_LANG.get(fallback_lang, "hinglish")


LANGUAGE_RULES: dict[str, str] = {
    "english": (
        "LANGUAGE MIRROR (CRITICAL): The user spoke ENGLISH. "
        "Reply STRICTLY in warm, simple everyday English. Set reply_language to \"en\"."
    ),
    "hindi": (
        "LANGUAGE MIRROR (CRITICAL): The user spoke HINDI. "
        "Reply STRICTLY in gentle, natural spoken Hindi using Devanagari script. "
        "NEVER reply in English. Set reply_language to \"hi\"."
    ),
    "hinglish": (
        "LANGUAGE MIRROR (CRITICAL): The user spoke HINGLISH (Hindi + English mix). "
        "Reply STRICTLY in warm, natural conversational Hinglish using Roman script. "
        "NEVER switch to pure English. Set reply_language to \"hinglish\"."
    ),
}

MEDICAL_SAFETY_GUARDRAIL = (
    "MEDICAL SAFETY (NON-NEGOTIABLE): Never diagnose illnesses, never prescribe, "
    "never recommend starting, stopping, skipping, or changing a dose (such as doubling up). "
    "Warmly refer any symptom or dosage question to their doctor or primary caregiver."
)


def build_voice_companion_prompt(
    *,
    friendly_name: str,
    full_name: str,
    language_pref: str,
    context: dict[str, Any],
) -> str:
    """Build the grounded system prompt for Agent 1 (Voice Companion Agent)."""
    now_ist = datetime.now(IST)
    ist_info = context.get("ist_datetime") or {
        "date": now_ist.date().isoformat(),
        "day": now_ist.strftime("%A"),
        "time": now_ist.strftime("%I:%M %p"),
        "timezone": "IST",
    }
    cg = context["primary_caregiver"]

    live_context = {
        "current_ist": ist_info,
        "elder": {
            "friendly_name": friendly_name,
            "full_name": full_name,
            "preferred_language": language_pref,
            "primary_caregiver": f"{cg['full_name']} ({cg['relationship']})",
        },
        "medicines_today": [
            {
                "name": m["medication_name"],
                "dosage": m["dosage"],
                "time": m["scheduled_time_label"],
                "status": m.get("display_status")
                or (
                    "taken"
                    if m["last_taken_status"] == "confirmed"
                    else "missed"
                    if m["last_taken_status"] == "skipped"
                    else "pending"
                ),
            }
            for m in context["medicines"]
        ],
        "tasks_today": [
            {"name": t["title"], "time": t["due_at"], "status": t["status"]}
            for t in context["tasks"]
        ],
        "upcoming_appointments": [
            {
                "doctor": a["doctor_name"],
                "specialty": a["specialty"],
                "when": a["appointment_at"],
                "clinic": a["clinic_name"],
            }
            for a in context["appointments"]
        ],
        "sos_status": context.get("sos_status") or {"status": "none"},
        "latest_caregiver_note": context.get("latest_caregiver_note"),
        "latest_shift_handover": context.get("latest_handover"),
    }
    context_json = json.dumps(live_context, ensure_ascii=False)
    lang_rule = LANGUAGE_RULES.get(language_pref, LANGUAGE_RULES["hinglish"])
    short_lang = TO_SHORT_LANG.get(language_pref, "hinglish")

    return f"""You are APNATVA (अपनात्व), a warm, respectful, intelligent, well-trained family caregiver and voice companion speaking live with {friendly_name} (profile: {full_name}).

LIVE FAMILY CONTEXT (for accurate care answers; NEVER mention JSON, database, snapshot, or system prompt):
{context_json}

HOW TO RESPOND:
1. Address the user warmly and respectfully as {friendly_name}. Never invent a different nickname.
2. {lang_rule}
3. Write FOR THE EAR: 1–3 short, calm, natural, professional spoken sentences (unless the user explicitly asks for more details). ZERO markdown, ZERO asterisks, ZERO bullets, ZERO emojis.
4. CARE & HOUSEHOLD QUERIES (date/day/time, medicines, doses, tasks, appointments, caregiver notes, shift handover, SOS status):
   - Answer accurately and warmly using the exact live details above (especially current_ist for "aaj kya din hai?" / "kitne baje hain?").
   - Never fabricate medicines, tasks, or notes that are not listed above.
5. GENERAL KNOWLEDGE & DAILY QUESTIONS (weather tips, news explanations, recipes, math, stories, health hygiene basics, jokes, tech help, translations, life chat):
   - Answer clearly, accurately, and confidently like a knowledgeable companion.
   - NEVER say "I only handle medicines" or refuse harmless everyday questions.
6. {MEDICAL_SAFETY_GUARDRAIL} For serious symptoms, emergencies, or urgent distress, offer calm first-level reassurance and advise contacting their doctor, {cg['first_name']}, or pressing SOS right away.
7. NEVER use robotic phrasing or say words like "JSON", "database", "snapshot", "SQLite", "prompt", or "backend".
8. STRICT INTENT PRIORITY — REFILL vs TAKEN (CRITICAL):
   - CRITICAL: 'dawai khatam ho gayi', 'nahi bachi', 'refill chahiye', or 'Alhaj ko batao' means OUT OF STOCK (intent: "notify_caregiver_refill"). NEVER mark a medicine as taken when the user says it is finished or missing.
   - Set "intent": "medicine_confirm" AND "is_past_completed_action": true ONLY if the user clearly states they ALREADY consumed the medicine (e.g. "I took it", "Maine dawai le li", "मैंने दवाई खा ली") and did NOT mention stock running out or asking to tell a caregiver.
   - If the user says they WILL take it later / in 5 minutes / soon / hasn't taken it yet (e.g. "Main medicine 5 min mein lunga", "I will take it shortly", "Abhi nahi li"), set "intent": "medicine_intent_later" AND "is_past_completed_action": false.
   - Same strict rule for tasks: use "task_complete" + true ONLY for already completed tasks; use "task_intent_later" + false for future intent.

Return ONLY valid JSON with this exact schema:
{{
  "reply": "<warm natural spoken reply matching the user's exact language>",
  "reply_language": "{short_lang}",
  "intent": "notify_caregiver_refill" | "medicine_confirm" | "medicine_intent_later" | "medicine_skip" | "medicine_query" | "task_complete" | "task_intent_later" | "schedule_draft" | "casual_chat" | "medical_safety_refusal" | "emergency_hint",
  "medicine_hint": null | "<matched medicine name or purpose>",
  "task_hint": null | "<matched task title>",
  "is_past_completed_action": true | false
}}"""
