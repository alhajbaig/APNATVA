"""Isolated Caregiver Voice Companion Blueprint (POST /api/caregiver/voice).

Strictly additive — ZERO modifications to elderly voice (talk.js / talk_api.py),
SAATHI ESP32 polling (saathi_api.py), SOS routes, or database schemas.

Supported intents for the currently active/selected elder:
- add_medicine         -> inserts approved medication_schedules row + notify_elder
- delete_medicine      -> fuzzy-matches & deletes active medicine in 1 shot
- add_task             -> inserts pending tasks row + notify_elder
- add_appointment      -> inserts scheduled appointments row + notify_elder
- delete_appointment   -> fuzzy-matches & deletes upcoming appointment/task in 1 shot
- send_missed_reminder -> activates today's IST reminder_events row (identical to
                          /api/reminders/send-now) + notify_elder so both Elder UI
                          and ESP32 SAATHI reflect it immediately
- query_status         -> answers from compact live SQLite snapshot (IST clock, meds,
                          tasks, appointments, active SOS)
- clarify / chat       -> asks 1 concise clarifying question or responds warmly
"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request, session

from agents import groq_client, reminder_escalation_agent as rea
from agents.prompts import LANGUAGE_RULES, TO_SHORT_LANG, detect_spoken_language
from database.db import get_db
from services.audit_logger import log_agent_action
from services.auth_helpers import (
    caregiver_owns_elder,
    get_authorized_elder_id,
    get_caregiver_row_for_user,
    get_elder_by_id,
    login_required,
    role_required,
)
from services.notifier import notify_elder

caregiver_voice_bp = Blueprint("caregiver_voice", __name__)
IST = ZoneInfo("Asia/Kolkata")
AGENT_NAME = "Caregiver Voice Assistant"

VALID_INTENTS = frozenset(
    {
        "add_medicine",
        "delete_medicine",
        "add_task",
        "add_appointment",
        "delete_appointment",
        "send_missed_reminder",
        "update_medicine_stock",
        "query_status",
        "clarify",
        "chat",
    }
)

_FUZZY_THRESHOLD = 0.65

_DELETE_VERB_RE = re.compile(
    r"\b(delete|remove|cancel|hata|hatao|hatado|band\s+kar|band\s+karo|band\s+kardo|band\s+kar\s+do|nikal\s+do|mitao)\b"
    r"|(?:डिलीट|हटा|हटाओ|हटादो|बंद\s*कर|कैंसल|रद्द|निकाल)",
    re.IGNORECASE,
)

_DELETE_NEGATION_RE = re.compile(
    r"\b(mat|don't|dont|do\s+not|not|nahi|nhi|never)\b|(?:मत|नहीं)",
    re.IGNORECASE,
)

_MED_TARGET_RE = re.compile(
    r"\b(dawai|dava|dawa|medicine|medicines|med|meds|goli|tablet|tablets|pill|pills|capsule|syrup|drop)\b"
    r"|(?:दवाई|दवा|गोली|मेडिसिन|टैबलेट)",
    re.IGNORECASE,
)

_APPT_TARGET_RE = re.compile(
    r"\b(appointment|appointments|appt|doctor\s+visit|doctor|visit|clinic|checkup|consultation)\b"
    r"|(?:अपॉइंटमेंट|डॉक्टर|विजिट|मुलाकात)",
    re.IGNORECASE,
)

_TASK_TARGET_RE = re.compile(
    r"\b(task|tasks|routine|kaam|reminder)\b|(?:टास्क|काम|रूटीन)",
    re.IGNORECASE,
)

_DEVA_SYNONYMS: tuple[tuple[str, str], ...] = (
    ("पैरासिटामोल", "paracetamol"),
    ("पेरासिटामोल", "paracetamol"),
    ("डोलो", "dolo"),
    ("क्रोसिन", "crocin"),
    ("मेटफॉर्मिन", "metformin"),
    ("मैटफॉर्मिन", "metformin"),
    ("एस्पिरिन", "aspirin"),
    ("पैनटोसिड", "pantocid"),
    ("पैंटोसिड", "pantocid"),
    ("इंसुलिन", "insulin"),
    ("विटामिन", "vitamin"),
    ("कैल्शियम", "calcium"),
    ("अम्लोडिपिन", "amlodipine"),
    ("टेलमीसार्टन", "telmisartan"),
    ("बीपी", "bp"),
    ("शुगर", "sugar"),
    ("डॉक्टर", "doctor"),
)

_STOP_WORDS = frozenset(
    {
        "delete", "remove", "cancel", "hata", "hatao", "hatado", "band", "kar", "karo",
        "kardo", "do", "de", "dijiye", "please", "plz", "ki", "ka", "ke", "ko", "se",
        "mein", "me", "par", "wala", "wali", "wale", "mera", "meri", "apna", "apni",
        "uska", "uski", "unke", "dawai", "dava", "dawa", "goli", "medicine", "medicines",
        "med", "meds", "tablet", "tablets", "pill", "pills", "appointment", "appointments",
        "appt", "doctor", "visit", "task", "tasks", "routine", "kaam", "aaj", "kal",
        "parso", "today", "tomorrow", "the", "my", "his", "her", "this", "that", "one",
        "ek", "all", "is", "are", "hai", "hain", "di", "diya", "gaya", "gayi", "nikal",
        "mitao", "from", "list", "schedule", "it", "usko", "isko", "for",
    }
)


def _normalize_match_text(text: str) -> str:
    s = (text or "").strip().lower()
    for deva, latin in _DEVA_SYNONYMS:
        if deva in s:
            s = s.replace(deva, f" {latin} ")
    s = re.sub(r"[^a-z0-9\u0900-\u097f\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _extract_target_query(raw_text: str) -> str:
    """Strip delete verbs, filler, and date words to isolate the item name."""
    norm = _normalize_match_text(raw_text)
    tokens = [t for t in norm.split() if t and t not in _STOP_WORDS]
    return " ".join(tokens).strip()


def _extract_relative_date_only(raw_date: str | None, fallback_text: str = "") -> str | None:
    """Return YYYY-MM-DD ONLY if the text explicitly mentions a date or aaj/kal/parso."""
    today = _now_ist().date()
    for text in (str(raw_date or "").strip(), str(fallback_text or "").strip()):
        if not text:
            continue
        m = _ISO_DATE_RE.search(text)
        if m:
            return m.group(1)
        low = text.lower()
        if any(w in low for w in ("kal", "tomorrow", "कल")):
            return (today + timedelta(days=1)).isoformat()
        if any(w in low for w in ("parso", "day after", "परसों")):
            return (today + timedelta(days=2)).isoformat()
        if any(w in low for w in ("aaj", "today", "आज")):
            return today.isoformat()
    return None


def _fuzzy_score(query: str, candidate: str) -> float:
    """Score similarity using substring match + SequenceMatcher (threshold >= 0.65)."""
    q = _normalize_match_text(query)
    c = _normalize_match_text(candidate)
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if len(q) >= 3 and (q in c or c in q):
        return 0.92
    best = difflib.SequenceMatcher(None, q, c).ratio()
    c_tokens = c.split()
    q_tokens = q.split()
    for qt in q_tokens:
        if len(qt) < 3:
            continue
        for ct in c_tokens:
            if len(ct) < 2:
                continue
            if qt == ct:
                best = max(best, 0.90)
            elif len(qt) >= 3 and len(ct) >= 3 and (qt in ct or ct in qt):
                best = max(best, 0.85)
            else:
                best = max(best, difflib.SequenceMatcher(None, qt, ct).ratio())
    return best


def _match_medicines_for_delete(
    conn: sqlite3.Connection,
    elderly_id: int,
    *,
    name_hint: str,
    raw_message: str,
    item_id: int | None = None,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, medication_name, dosage, scheduled_time, scheduled_time_label
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1
        ORDER BY scheduled_time ASC, id ASC
        """,
        (elderly_id,),
    ).fetchall()
    meds = [dict(r) for r in rows]
    if not meds:
        return []

    if item_id is not None:
        by_id = [m for m in meds if int(m["id"]) == int(item_id)]
        if by_id:
            return by_id

    query = _extract_target_query(name_hint) or _extract_target_query(raw_message)
    if not query:
        # User said "dawai delete karo" without naming one.
        return meds

    scored: list[tuple[float, dict[str, Any]]] = []
    for med in meds:
        # Match against name alone and name+dosage so "dolo 650" matches "Dolo (650mg)".
        s1 = _fuzzy_score(query, str(med["medication_name"] or ""))
        s2 = _fuzzy_score(query, f"{med['medication_name']} {med['dosage'] or ''}")
        score = max(s1, s2)
        if score >= _FUZZY_THRESHOLD:
            scored.append((score, med))

    if not scored:
        return []
    scored.sort(key=lambda pair: (-pair[0], str(pair[1]["scheduled_time"])))
    top_score = scored[0][0]
    # Keep exact/substring winners cleanly separated from weaker fuzzy hits.
    if top_score >= 0.85:
        strong = [m for sc, m in scored if sc >= 0.85]
        return strong
    return [m for sc, m in scored if sc >= top_score - 0.08]


def _match_appts_or_tasks_for_delete(
    conn: sqlite3.Connection,
    elderly_id: int,
    *,
    title_hint: str,
    date_hint: str | None,
    raw_message: str,
    item_type_hint: str | None = None,
    item_id: int | None = None,
) -> list[dict[str, Any]]:
    appts = [
        {
            "kind": "appointment",
            "id": int(r["id"]),
            "title": str(r["doctor_name"] or "Appointment"),
            "sub": str(r["specialty"] or ""),
            "clinic": str(r["clinic_name"] or ""),
            "when": str(r["appointment_at"] or ""),
            "date": str(r["appointment_at"] or "")[:10],
        }
        for r in conn.execute(
            """
            SELECT id, doctor_name, specialty, clinic_name, appointment_at
            FROM appointments
            WHERE elderly_id = ? AND status IN ('scheduled', 'confirmed', 'rescheduled', 'draft')
            ORDER BY appointment_at ASC, id ASC
            """,
            (elderly_id,),
        ).fetchall()
    ]
    tasks = [
        {
            "kind": "task",
            "id": int(r["id"]),
            "title": str(r["title"] or "Task"),
            "sub": str(r["description"] or ""),
            "clinic": "",
            "when": str(r["due_at"] or ""),
            "date": str(r["due_at"] or "")[:10],
        }
        for r in conn.execute(
            """
            SELECT id, title, description, due_at
            FROM tasks
            WHERE elderly_id = ? AND status IN ('pending', 'in_progress', 'draft')
            ORDER BY due_at ASC, id ASC
            """,
            (elderly_id,),
        ).fetchall()
    ]

    hint_kind = (item_type_hint or "").strip().lower()
    wants_task = hint_kind == "task" or (
        bool(_TASK_TARGET_RE.search(raw_message)) and not bool(_APPT_TARGET_RE.search(raw_message))
    )
    wants_appt = hint_kind == "appointment" or bool(_APPT_TARGET_RE.search(raw_message))

    if wants_task and tasks:
        pool = tasks
    elif wants_appt and appts:
        pool = appts
    else:
        pool = appts + tasks

    if not pool:
        return []

    if item_id is not None:
        by_id = [it for it in pool if it["id"] == int(item_id)]
        if by_id:
            return by_id

    target_date = _extract_relative_date_only(date_hint, raw_message)
    if target_date:
        date_matches = [it for it in pool if it["date"] == target_date]
        if date_matches:
            pool = date_matches
        elif not _extract_target_query(title_hint):
            return []

    query = _extract_target_query(title_hint) or _extract_target_query(raw_message)
    if not query:
        return pool

    scored: list[tuple[float, dict[str, Any]]] = []
    for it in pool:
        candidate = f"{it['title']} {it['sub']} {it['clinic']}".strip()
        score = _fuzzy_score(query, candidate)
        if score >= _FUZZY_THRESHOLD:
            scored.append((score, it))

    if not scored:
        return []
    scored.sort(key=lambda pair: (-pair[0], pair[1]["when"]))
    top_score = scored[0][0]
    if top_score >= 0.85:
        return [it for sc, it in scored if sc >= 0.85]
    return [it for sc, it in scored if sc >= top_score - 0.08]


def _detect_explicit_delete_override(
    conn: sqlite3.Connection,
    elderly_id: int,
    message: str,
    current_intent: str,
) -> str | None:
    """Force delete intent when user clearly asks to delete and LLM hesitated/clarified."""
    if current_intent in {"delete_medicine", "delete_appointment", "update_medicine_stock"}:
        return None
    if not _DELETE_VERB_RE.search(message) or _DELETE_NEGATION_RE.search(message):
        return None
    # Never hijack refill / out-of-stock / add commands.
    low = message.lower()
    if any(k in low for k in ("khatam", "refill", "stock", "add", "bhej", "buy", "la do", "खत्म")):
        return None

    if _APPT_TARGET_RE.search(message) or _TASK_TARGET_RE.search(message):
        return "delete_appointment"
    if _MED_TARGET_RE.search(message):
        return "delete_medicine"

    # Implicit delete like "Paracetamol hata do" or "Dolo 650 delete karo" (no "medicine" keyword).
    med_hits = _match_medicines_for_delete(conn, elderly_id, name_hint="", raw_message=message)
    if med_hits:
        return "delete_medicine"
    appt_hits = _match_appts_or_tasks_for_delete(
        conn, elderly_id, title_hint="", date_hint=None, raw_message=message
    )
    if appt_hits:
        return "delete_appointment"
    return None

_TIME_WORD_DEFAULTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("subah", "morning", "breakfast", "nashta", "nashte", "सुबह", "नाश्त"), "08:00"),
    (("dopahar", "afternoon", "lunch", "khana", "khane", "दोपहर", "लंच"), "13:30"),
    (("shaam", "evening", "chai", "tea", "शाम", "चाय"), "17:30"),
    (("raat", "night", "dinner", "bedtime", "sone", "रात", "डिनर", "सोने"), "21:00"),
)

_HHMM_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje|बजे)?\b", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def _now_ist() -> datetime:
    return datetime.now(IST)


def _now_iso() -> str:
    return _now_ist().isoformat(timespec="seconds")


def _fmt_time_label(hhmm: str) -> str:
    try:
        dt = datetime.strptime(hhmm, "%H:%M")
        return dt.strftime("%I:%M %p")
    except ValueError:
        return hhmm


def _infer_hhmm(raw_time: str | None, fallback_text: str = "") -> str | None:
    """Resolve 24h HH:MM from LLM output or natural Hindi/Hinglish/English time cues."""
    candidates = [str(raw_time or "").strip(), str(fallback_text or "").strip()]
    for text in candidates:
        if not text:
            continue
        low = text.lower()
        exact = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", low)
        if exact:
            return f"{int(exact.group(1)):02d}:{int(exact.group(2)):02d}"

        for m in _HHMM_RE.finditer(low):
            hr = int(m.group(1))
            mn = int(m.group(2) or "0")
            mer = (m.group(3) or "").lower()
            if not (0 <= mn <= 59):
                continue
            if mer == "pm" and hr < 12:
                hr += 12
            elif mer == "am" and hr == 12:
                hr = 0
            elif mer in {"baje", "बजे"}:
                if any(w in low for w in ("shaam", "evening", "raat", "night", "dopahar", "afternoon", "शाम", "रात", "दोपहर")):
                    if 1 <= hr < 12:
                        hr += 12
            elif not mer and ":" not in m.group(0):
                # Bare integer with no AM/PM/baje/colon (e.g., "650" or "1 tablet") — skip
                continue
            if 0 <= hr <= 23:
                return f"{hr:02d}:{mn:02d}"

        for keywords, default_hhmm in _TIME_WORD_DEFAULTS:
            if any(k in low for k in keywords):
                return default_hhmm
    return None


def _resolve_date_ist(raw_date: str | None, fallback_text: str = "") -> str:
    """Resolve aaj/today/kal/tomorrow or explicit YYYY-MM-DD in IST."""
    today = _now_ist().date()
    for text in (str(raw_date or "").strip(), str(fallback_text or "").strip()):
        if not text:
            continue
        m = _ISO_DATE_RE.search(text)
        if m:
            return m.group(1)
        low = text.lower()
        if any(w in low for w in ("kal", "tomorrow", "कल")):
            return (today + timedelta(days=1)).isoformat()
        if any(w in low for w in ("parso", "day after", "परसों")):
            return (today + timedelta(days=2)).isoformat()
        if any(w in low for w in ("aaj", "today", "आज")):
            return today.isoformat()
    return today.isoformat()


def _build_caregiver_snapshot(conn: sqlite3.Connection, elderly_id: int) -> dict[str, Any]:
    now = _now_ist()
    elder = get_elder_by_id(conn, elderly_id) or {}
    raw_med_rows = conn.execute(
        """
        SELECT id, medication_name, dosage, scheduled_time, scheduled_time_label,
               approval_status, last_taken_status, last_taken_at, stock_count
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1
        ORDER BY scheduled_time ASC, id ASC
        LIMIT 20
        """,
        (elderly_id,),
    ).fetchall()

    meds = []
    today_taken = []
    today_pending = []
    today_skipped = []
    for r in raw_med_rows:
        st_raw = r["last_taken_status"]
        taken_hhmm = None
        if r["last_taken_at"]:
            try:
                dt = datetime.fromisoformat(str(r["last_taken_at"]).replace("Z", "+00:00"))
                if dt.tzinfo is not None:
                    dt = dt.astimezone(IST)
                taken_hhmm = dt.strftime("%H:%M")
            except ValueError:
                taken_hhmm = str(r["last_taken_at"])[11:16] or None

        st_label = "taken" if st_raw == "confirmed" else "skipped" if st_raw == "skipped" else "pending"
        meds.append(
            {
                "id": int(r["id"]),
                "name": r["medication_name"],
                "dosage": r["dosage"],
                "time": r["scheduled_time_label"],
                "scheduled_time": r["scheduled_time"],
                "approval": r["approval_status"],
                "status": st_label,
                "taken_at": taken_hhmm,
                "stock_count": r["stock_count"] if "stock_count" in r.keys() else None,
            }
        )
        if r["approval_status"] == "approved":
            if st_raw == "confirmed":
                today_taken.append(
                    {
                        "name": r["medication_name"],
                        "dosage": r["dosage"],
                        "scheduled_time": r["scheduled_time"],
                        "taken_at": taken_hhmm or r["scheduled_time"],
                    }
                )
            elif st_raw == "skipped":
                today_skipped.append(
                    {
                        "name": r["medication_name"],
                        "dosage": r["dosage"],
                        "scheduled_time": r["scheduled_time"],
                    }
                )
            else:
                today_pending.append(
                    {
                        "name": r["medication_name"],
                        "dosage": r["dosage"],
                        "scheduled_time": r["scheduled_time"],
                    }
                )
    tasks = [
        {"id": int(r["id"]), "title": r["title"], "due_at": r["due_at"], "status": r["status"]}
        for r in conn.execute(
            """
            SELECT id, title, due_at, status FROM tasks
            WHERE elderly_id = ? AND status IN ('pending', 'in_progress', 'completed', 'draft')
            ORDER BY due_at ASC, id ASC LIMIT 8
            """,
            (elderly_id,),
        ).fetchall()
    ]
    appts = [
        {"id": int(r["id"]), "doctor": r["doctor_name"], "specialty": r["specialty"], "when": r["appointment_at"], "status": r["status"]}
        for r in conn.execute(
            """
            SELECT id, doctor_name, specialty, appointment_at, status FROM appointments
            WHERE elderly_id = ? AND status IN ('scheduled', 'confirmed', 'rescheduled', 'draft')
            ORDER BY appointment_at ASC LIMIT 6
            """,
            (elderly_id,),
        ).fetchall()
    ]
    sos_rows = conn.execute(
        """
        SELECT status, message, triggered_at FROM emergency_alerts
        WHERE elderly_id = ? AND status IN ('active', 'acknowledged')
        ORDER BY triggered_at DESC, id DESC LIMIT 3
        """,
        (elderly_id,),
    ).fetchall()
    unread_count = conn.execute(
        """
        SELECT COUNT(*) FROM notifications
        WHERE recipient_user_id = ? AND COALESCE(recipient_role, 'caregiver') = 'caregiver'
          AND elderly_id = ? AND is_read = 0
        """,
        (int(session["user_id"]), elderly_id),
    ).fetchone()[0]

    return {
        "current_ist": {
            "date": now.date().isoformat(),
            "day": now.strftime("%A"),
            "time": now.strftime("%I:%M %p"),
            "tz": "Asia/Kolkata",
        },
        "active_elder": {
            "id": elderly_id,
            "display_name": elder.get("display_name") or elder.get("full_name") or "Elder",
            "full_name": elder.get("full_name") or "Elder",
        },
        "today_medicines_taken": today_taken,
        "today_medicines_pending": today_pending,
        "today_medicines_skipped": today_skipped,
        "medicines": meds,
        "tasks": tasks,
        "appointments": appts,
        "active_alerts": [dict(r) for r in sos_rows],
        "unread_notifications": int(unread_count or 0),
    }


def _build_system_prompt(snapshot: dict[str, Any], language: str) -> str:
    elder_name = snapshot["active_elder"]["display_name"]
    snap_json = json.dumps(snapshot, ensure_ascii=False)
    lang_rule = LANGUAGE_RULES.get(language, LANGUAGE_RULES["hinglish"])
    return f"""You are APNATVA Caregiver Voice Assistant ("Ask SAATHI") helping a family caregiver manage care for {elder_name}.

LIVE HOUSEHOLD CONTEXT (IST):
{snap_json}

SUPPORTED INTENTS (pick exactly one):
1. "add_medicine": caregiver wants to add a medicine for {elder_name}.
   params: {{ "name": string, "dosage": string, "time": "HH:MM" (24h, infer from subah=08:00, dopahar=13:30, shaam=17:30, raat=21:00 if hinted, else null), "notes": string }}
   - If medicine name is missing, use intent "clarify" instead.
2. "add_task": caregiver wants to add a daily routine/task for {elder_name}.
   params: {{ "title": string, "time": "HH:MM" or null, "date": "YYYY-MM-DD" or null, "notes": string }}
   - If task title is missing, use intent "clarify".
3. "add_appointment": caregiver wants to schedule a doctor appointment for {elder_name}.
   params: {{ "doctor": string, "specialty": string, "date": "YYYY-MM-DD" (resolve aaj/kal using current_ist.date), "time": "HH:MM" or null, "clinic": string, "notes": string }}
   - If doctor/title is missing, use intent "clarify".
4. "send_missed_reminder": caregiver asks to remind {elder_name} about pending/missed/untaken medicine(s).
   params: {{ "medicine_name": string or null }}
5. "update_medicine_stock": caregiver reports buying, sending, adding, or setting remaining tablet/dose stock for a medicine (e.g., "Paracetamol ka stock update karo, 20 tablet add kar do", "Dolo 650 ki 1 strip (10 goli) bhej di hai", "Set BP tablet stock to 30").
   params: {{ "medicine_name": string, "quantity": integer, "mode": "add" | "set" }}
   - Use "add" for "add / bhej di / la di / le aaye / +1 strip"; use "set" for "set to / total / ab X hai".
   - If medicine name or quantity is missing, use intent "clarify".
6. "query_status": caregiver asks about today's pending/taken medicines, tasks, appointments, date/time, or alerts/SOS.
   params: {{}}
   - CRITICAL: Whenever the caregiver asks which medicines were taken ("kaun kaun si li hai", "which medicines taken"), pending ("baaki hai", "remaining"), or skipped today, ALWAYS explicitly read out EVERY actual medicine name (plus time) from `today_medicines_taken`, `today_medicines_pending`, or `today_medicines_skipped`! Never reply vaguely without naming the medicines.
7. "delete_medicine": caregiver wants to delete/remove/stop a medicine (e.g., "dawai hata do", "medicine delete karo", "Paracetamol remove karo", "Dolo band karo", "delete medicine").
   params: {{ "name": string, "id": integer or null }}
   - ALWAYS emit "delete_medicine" immediately — NEVER ask for confirmation, dosage, or timing.
8. "delete_appointment": caregiver wants to delete/cancel/remove an appointment OR task (e.g., "appointment delete karo", "doctor visit hata do", "task remove karo", "kal wala appointment cancel", "delete appointment").
   params: {{ "title": string, "date": "YYYY-MM-DD" or null, "item_type": "appointment" | "task" | null, "id": integer or null }}
   - ALWAYS emit "delete_appointment" immediately — NEVER ask for confirmation, date, or time.
9. "clarify": missing critical info or ambiguous command. Ask 1 short clarifying question in "reply".
10. "chat": brief greeting or general question unrelated to a DB action.

STRICT RULES:
- {lang_rule}
- NEVER switch to English when the selected language is "hindi" or "hinglish", even if medicine names like "Dolo 650" or "Paracetamol" appear.
- Keep "reply" short (1–2 sentences), warm, and professional — ready to be spoken aloud. Zero markdown, zero emojis.
- Never mention "JSON", "database", "snapshot", or "SQLite".
- Never fabricate medicines, alerts, or appointments not in LIVE HOUSEHOLD CONTEXT.
- Return ONLY valid JSON with exact schema:
{{
  "intent": "add_medicine" | "delete_medicine" | "add_task" | "add_appointment" | "delete_appointment" | "send_missed_reminder" | "update_medicine_stock" | "query_status" | "clarify" | "chat",
  "params": {{}},
  "reply": "<short warm spoken reply strictly in the locked language>"
}}"""


def _parse_json_dict(raw: str) -> dict[str, Any]:
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", raw or "", flags=re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return {"intent": "chat", "params": {}, "reply": (raw or "").strip()}


def _format_med_status_answer(snapshot: dict[str, Any], message: str, lang: str) -> str:
    """Build exact, name-explicit reply from today_medicines_taken / pending / skipped."""
    elder_name = snapshot["active_elder"]["display_name"]
    taken = snapshot.get("today_medicines_taken") or []
    pending = snapshot.get("today_medicines_pending") or []
    skipped = snapshot.get("today_medicines_skipped") or []
    low = (message or "").lower()

    asks_taken = any(k in low for k in ("li hai", "li hain", "le li", "taken", "took", "khayi", "kha li", "ली है", "ली हैं", "खा ली"))
    asks_pending = any(k in low for k in ("baaki", "baki", "pending", "remaining", "left", "nhi li", "nahi li", "बाकी", "बची"))

    def fmt(items: list[dict[str, Any]], use_taken_at: bool = False) -> str:
        out = []
        for m in items:
            tm = m.get("taken_at") if (use_taken_at and m.get("taken_at")) else m.get("scheduled_time")
            out.append(f"{m['name']} ({m['dosage']}, {tm})" if tm else f"{m['name']} ({m['dosage']})")
        return ", ".join(out)

    parts: list[str] = []
    if asks_taken or (not asks_taken and not asks_pending):
        if taken:
            t_str = fmt(taken, use_taken_at=True)
            parts.append(
                f"Today {elder_name} took: {t_str}."
                if lang == "english"
                else f"आज {elder_name} ने ये दवाइयाँ ली हैं: {t_str}।"
                if lang == "hindi"
                else f"Aaj {elder_name} ne ye dawaiyaan li hain: {t_str}."
            )
        else:
            parts.append(
                f"{elder_name} has not taken any medicines yet today."
                if lang == "english"
                else f"आज {elder_name} ने अभी तक कोई दवाई नहीं ली है।"
                if lang == "hindi"
                else f"Aaj {elder_name} ne abhi tak koi dawai nahi li hai."
            )

    if asks_pending or (not asks_taken and not asks_pending):
        if pending:
            p_str = fmt(pending)
            parts.append(
                f"Pending: {p_str}."
                if lang == "english"
                else f"बाकी दवाइयाँ: {p_str}।"
                if lang == "hindi"
                else f"Baaki dawaiyaan: {p_str}."
            )
        elif taken:
            parts.append(
                "All approved medicines for today are taken."
                if lang == "english"
                else "आज की सभी दवाइयाँ पूरी हो चुकी हैं।"
                if lang == "hindi"
                else "Aaj ki saari approved dawaiyaan li ja chuki hain."
            )

    if skipped:
        s_str = fmt(skipped)
        parts.append(
            f"Skipped: {s_str}."
            if lang == "english"
            else f"छोड़ी गई: {s_str}।"
            if lang == "hindi"
            else f"Skipped: {s_str}."
        )
    return " ".join(parts)


def _fallback_parse(message: str, snapshot: dict[str, Any], lang: str) -> dict[str, Any]:
    """Deterministic fallback when Groq LLM is temporarily unreachable."""
    low = message.lower()
    elder_name = snapshot["active_elder"]["display_name"]
    if _DELETE_VERB_RE.search(message) and not _DELETE_NEGATION_RE.search(message):
        if _APPT_TARGET_RE.search(message) or _TASK_TARGET_RE.search(message):
            return {"intent": "delete_appointment", "params": {"title": _extract_target_query(message)}, "reply": ""}
        if _MED_TARGET_RE.search(message):
            return {"intent": "delete_medicine", "params": {"name": _extract_target_query(message)}, "reply": ""}
        # Check if query directly matches an active medicine in snapshot
        q = _extract_target_query(message)
        if q:
            if any(_fuzzy_score(q, m["name"]) >= _FUZZY_THRESHOLD for m in snapshot.get("medicines") or []):
                return {"intent": "delete_medicine", "params": {"name": q}, "reply": ""}
            if any(_fuzzy_score(q, a["doctor"]) >= _FUZZY_THRESHOLD for a in snapshot.get("appointments") or []):
                return {"intent": "delete_appointment", "params": {"title": q}, "reply": ""}
    if any(k in low for k in ("reminder", "remind", "yaad dila", "रिमाइंडर")) and any(
        k in low for k in ("dawai", "dava", "med", "goli", "दवाई", "दवा")
    ):
        return {
            "intent": "send_missed_reminder",
            "params": {},
            "reply": f"{elder_name} ko pending medicine ka reminder bhej raha hoon.",
        }
    if any(k in low for k in ("kaun", "baaki", "baki", "pending", "taken", "li hai", "li hain", "dawai", "dava", "medicine", "alert", "sos", "status", "kitne baje", "kya din", "कौन", "बाकी", "ली है")):
        med_ans = _format_med_status_answer(snapshot, message, lang)
        alerts_n = len(snapshot["active_alerts"])
        a_txt = (
            (f" Active alerts: {alerts_n}." if alerts_n else " No active SOS alerts.")
            if lang == "english"
            else (f" {alerts_n} active alert hai." if alerts_n else " Koi active SOS alert nahi hai.")
        )
        return {"intent": "query_status", "params": {}, "reply": f"{med_ans}{a_txt if ('alert' in low or 'sos' in low) else ''}"}
    return {
        "intent": "clarify",
        "params": {},
        "reply": (
            "Please repeat clearly — for example, add a medicine, task, appointment, or send a reminder."
            if lang == "english"
            else "Kripya thoda saaf batayein — jaise dawai add karna, task add karna, ya reminder bhejna."
        ),
    }


def _execute_intent(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    caregiver_user_id: int,
    intent: str,
    params: dict[str, Any],
    raw_message: str,
    lang: str,
    elder_name: str,
    fallback_reply: str,
) -> tuple[bool, dict[str, Any] | None, str]:
    """Execute validated DB action reusing existing schema & helpers.

    Returns (mutated_db, action_summary, final_reply).
    """
    cg_row = get_caregiver_row_for_user(conn, caregiver_user_id, elderly_id)
    cg_id = int(cg_row["id"]) if cg_row else None
    cg_first = (session.get("name") or "Caregiver").split()[0]
    now_dt = _now_ist()
    now_iso = now_dt.isoformat(timespec="seconds")
    today_str = now_dt.date().isoformat()

    if intent == "add_medicine":
        med_name = str(params.get("name") or params.get("medication_name") or "").strip()
        if len(med_name) < 2:
            return False, None, (
                "Which medicine should I add? Please share its name."
                if lang == "english"
                else "Kaunsi medicine add karni hai? Kripya dawai ka naam batayein."
            )
        dosage = str(params.get("dosage") or "").strip() or "1 dose"
        hhmm = _infer_hhmm(params.get("time"), raw_message) or "08:00"
        time_label = _fmt_time_label(hhmm)
        instructions = str(params.get("notes") or params.get("instructions") or "").strip() or "As prescribed"
        purpose = str(params.get("purpose") or "Daily Care").strip()

        try:
            cur = conn.execute(
                """
                INSERT INTO medication_schedules (
                    elderly_id, approved_by_caregiver_id, medication_name, dosage, purpose,
                    scheduled_time, scheduled_time_label, frequency,
                    instructions, instructions_hi, instructions_hinglish,
                    approval_status, is_active, last_taken_status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'Daily', ?, ?, ?, 'approved', 1, 'unconfirmed', ?, ?)
                """,
                (
                    elderly_id, cg_id, med_name, dosage, purpose,
                    hhmm, time_label,
                    instructions, instructions, instructions,
                    now_iso, now_iso,
                ),
            )
            med_id = int(cur.lastrowid)
            log_agent_action(
                conn,
                elderly_id=elderly_id,
                agent_name=AGENT_NAME,
                action_type="voice_add_medicine",
                summary=f"[{elder_name}] {cg_first} added {med_name} ({dosage}) at {time_label} via voice.",
                related_table="medication_schedules",
                related_record_id=med_id,
                metadata={"elder_name": elder_name, "medication_name": med_name, "time": hhmm},
            )
            notify_elder(
                conn,
                elderly_id=elderly_id,
                notif_type="medicine_added",
                title=f"New medicine: {med_name}",
                message=f"New medicine added: {med_name} ({dosage}) at {time_label}",
                related_table="medication_schedules",
                related_record_id=med_id,
                created_at=now_iso,
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            return False, None, (
                f"{med_name} at {time_label} is already in {elder_name}'s schedule."
                if lang == "english"
                else f"{elder_name} ke schedule mein {med_name} ({time_label}) pehle se maujood hai."
            )

        reply = fallback_reply or (
            f"Added {med_name} ({dosage}) at {time_label} for {elder_name}."
            if lang == "english"
            else f"{elder_name} ke liye {med_name} ({dosage}) {time_label} par add kar di hai."
        )
        return True, {"type": "add_medicine", "id": med_id, "label": f"{med_name} · {time_label}"}, reply

    if intent == "delete_medicine":
        name_hint = str(params.get("name") or params.get("medication_name") or "").strip()
        raw_id = params.get("id")
        try:
            item_id = int(raw_id) if raw_id is not None and str(raw_id).strip() != "" else None
        except (TypeError, ValueError):
            item_id = None

        matches = _match_medicines_for_delete(
            conn,
            elderly_id,
            name_hint=name_hint,
            raw_message=raw_message,
            item_id=item_id,
        )
        if not matches:
            return False, None, (
                f"I couldn't find a matching active medicine for {elder_name}."
                if lang == "english"
                else f"{elder_name} की सक्रिय दवाइयों में यह नाम नहीं मिला।"
                if lang == "hindi"
                else f"{elder_name} ki active medicines mein ye dawai nahi mili."
            )
        if len(matches) > 1:
            opts = ", ".join(
                f"{m['medication_name']} ({m['scheduled_time_label']})" for m in matches[:3]
            )
            return False, None, (
                f"I found multiple medicines: {opts}. Which one should I delete?"
                if lang == "english"
                else f"कई दवाइयाँ मिलीं: {opts}। इनमें से कौनसी हटानी है?"
                if lang == "hindi"
                else f"Kai dawaiyaan mili: {opts}. Inmein se kaunsi delete karni hai?"
            )

        target = matches[0]
        med_id = int(target["id"])
        med_name = str(target["medication_name"])
        conn.execute(
            "DELETE FROM reminder_events WHERE elderly_id = ? AND item_type = 'medicine' AND item_id = ?",
            (elderly_id, med_id),
        )
        conn.execute(
            "DELETE FROM medication_schedules WHERE id = ? AND elderly_id = ?",
            (med_id, elderly_id),
        )
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=AGENT_NAME,
            action_type="voice_delete_medicine",
            summary=f"[{elder_name}] {cg_first} deleted medicine {med_name} via voice.",
            related_table="medication_schedules",
            related_record_id=med_id,
            metadata={"elder_name": elder_name, "medication_name": med_name},
        )
        conn.commit()
        reply = {
            "english": f"Done — {med_name} has been deleted.",
            "hindi": f"हो गया — {med_name} हटा दी गई है।",
            "hinglish": f"Done — {med_name} delete kar di gayi hai.",
        }.get(lang, f"Done — {med_name} delete kar di gayi hai.")
        return True, {"type": "delete_medicine", "id": med_id, "label": f"Deleted {med_name}"}, reply

    if intent == "delete_appointment":
        title_hint = str(
            params.get("title") or params.get("doctor") or params.get("name") or ""
        ).strip()
        date_hint = str(params.get("date") or "").strip() or None
        item_type_hint = str(params.get("item_type") or "").strip() or None
        raw_id = params.get("id")
        try:
            item_id = int(raw_id) if raw_id is not None and str(raw_id).strip() != "" else None
        except (TypeError, ValueError):
            item_id = None

        matches = _match_appts_or_tasks_for_delete(
            conn,
            elderly_id,
            title_hint=title_hint,
            date_hint=date_hint,
            raw_message=raw_message,
            item_type_hint=item_type_hint,
            item_id=item_id,
        )
        if not matches:
            return False, None, (
                f"I couldn't find any matching upcoming appointment or task for {elder_name}."
                if lang == "english"
                else f"{elder_name} के लिए कोई मिलता-जुलता अपॉइंटमेंट या टास्क नहीं मिला।"
                if lang == "hindi"
                else f"{elder_name} ke liye koi matching upcoming appointment ya task nahi mila."
            )
        if len(matches) > 1:
            opts = ", ".join(
                f"{m['title']} ({m['date'] or 'upcoming'})" for m in matches[:3]
            )
            return False, None, (
                f"I found multiple matches: {opts}. Which one should I delete?"
                if lang == "english"
                else f"कई विकल्प मिले: {opts}। इनमें से कौनसा हटाना है?"
                if lang == "hindi"
                else f"Kai options mile: {opts}. Inmein se kaunsa delete karna hai?"
            )

        target = matches[0]
        rec_id = int(target["id"])
        rec_title = str(target["title"])
        rec_date = str(target["date"] or "upcoming")
        if target["kind"] == "task":
            conn.execute(
                "DELETE FROM reminder_events WHERE elderly_id = ? AND item_type = 'task' AND item_id = ?",
                (elderly_id, rec_id),
            )
            conn.execute("DELETE FROM tasks WHERE id = ? AND elderly_id = ?", (rec_id, elderly_id))
            rel_table = "tasks"
            action_type = "voice_delete_task"
        else:
            conn.execute(
                "DELETE FROM appointments WHERE id = ? AND elderly_id = ?",
                (rec_id, elderly_id),
            )
            rel_table = "appointments"
            action_type = "voice_delete_appointment"

        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=AGENT_NAME,
            action_type=action_type,
            summary=f"[{elder_name}] {cg_first} deleted {target['kind']} '{rec_title}' ({rec_date}) via voice.",
            related_table=rel_table,
            related_record_id=rec_id,
            metadata={"elder_name": elder_name, "title": rec_title, "date": rec_date},
        )
        conn.commit()
        reply = {
            "english": f"Done — {rec_title} ({rec_date}) has been deleted.",
            "hindi": f"हो गया — {rec_title} ({rec_date}) हटा दिया गया है।",
            "hinglish": f"Done — {rec_title} ({rec_date}) delete kar diya gaya hai.",
        }.get(lang, f"Done — {rec_title} ({rec_date}) delete kar diya gaya hai.")
        return True, {"type": "delete_appointment", "id": rec_id, "label": f"Deleted {rec_title}"}, reply

    if intent == "add_task":
        title = str(params.get("title") or params.get("name") or "").strip()
        if len(title) < 2:
            return False, None, (
                "What task should I add for them?"
                if lang == "english"
                else "Kaunsa task add karna hai? Kripya naam batayein."
            )
        hhmm = _infer_hhmm(params.get("time"), raw_message) or "09:00"
        date_str = _resolve_date_ist(params.get("date"), raw_message)
        due_at = f"{date_str}T{hhmm}"
        notes = str(params.get("notes") or params.get("description") or "").strip() or None

        cur = conn.execute(
            """
            INSERT INTO tasks (
                elderly_id, assigned_caregiver_id, title, description,
                category, priority, due_at, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'routine', 'normal', ?, 'pending', ?, ?)
            """,
            (elderly_id, cg_id, title, notes, due_at, now_iso, now_iso),
        )
        tid = int(cur.lastrowid)
        time_label = _fmt_time_label(hhmm)
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=AGENT_NAME,
            action_type="voice_add_task",
            summary=f"[{elder_name}] {cg_first} added task '{title}' ({due_at}) via voice.",
            related_table="tasks",
            related_record_id=tid,
            metadata={"elder_name": elder_name, "title": title, "due_at": due_at},
        )
        notify_elder(
            conn,
            elderly_id=elderly_id,
            notif_type="task_assigned",
            title=f"New task: {title}",
            message=f"New task from {cg_first}: {title} at {time_label}",
            related_table="tasks",
            related_record_id=tid,
            created_at=now_iso,
        )
        conn.commit()
        reply = fallback_reply or (
            f"Added task '{title}' at {time_label} for {elder_name}."
            if lang == "english"
            else f"{elder_name} ke liye '{title}' task {time_label} par add kar diya hai."
        )
        return True, {"type": "add_task", "id": tid, "label": f"{title} · {time_label}"}, reply

    if intent == "add_appointment":
        doctor = str(params.get("doctor") or params.get("title") or params.get("doctor_name") or "").strip()
        if len(doctor) < 2:
            return False, None, (
                "Which doctor or appointment title should I schedule?"
                if lang == "english"
                else "Kis doctor ke saath appointment add karni hai?"
            )
        specialty = str(params.get("specialty") or "General Consultation").strip()
        clinic = str(params.get("clinic") or params.get("clinic_name") or "").strip() or None
        notes = str(params.get("notes") or "").strip() or None
        date_str = _resolve_date_ist(params.get("date"), raw_message)
        hhmm = _infer_hhmm(params.get("time"), raw_message) or "10:00"
        appt_at = f"{date_str}T{hhmm}"
        time_label = _fmt_time_label(hhmm)

        cur = conn.execute(
            """
            INSERT INTO appointments (
                elderly_id, caregiver_id, doctor_name, specialty,
                clinic_name, appointment_at, notes, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled', ?, ?)
            """,
            (elderly_id, cg_id, doctor, specialty, clinic, appt_at, notes, now_iso, now_iso),
        )
        aid = int(cur.lastrowid)
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=AGENT_NAME,
            action_type="voice_add_appointment",
            summary=f"[{elder_name}] {cg_first} scheduled {doctor} ({appt_at}) via voice.",
            related_table="appointments",
            related_record_id=aid,
            metadata={"elder_name": elder_name, "doctor_name": doctor, "appointment_at": appt_at},
        )
        notify_elder(
            conn,
            elderly_id=elderly_id,
            notif_type="draft_approved",
            title=f"Visit scheduled: {doctor}",
            message=f"Confirmed: {doctor} on {date_str} at {time_label}",
            related_table="appointments",
            related_record_id=aid,
            created_at=now_iso,
        )
        conn.commit()
        reply = fallback_reply or (
            f"Scheduled appointment with {doctor} on {date_str} at {time_label}."
            if lang == "english"
            else f"{doctor} ke saath {date_str} ko {time_label} par appointment add kar di hai."
        )
        return True, {"type": "add_appointment", "id": aid, "label": f"{doctor} · {date_str} {time_label}"}, reply

    if intent == "send_missed_reminder":
        hint = str(params.get("medicine_name") or "").strip().lower()
        rows = conn.execute(
            """
            SELECT id, medication_name, dosage, scheduled_time, scheduled_time_label
            FROM medication_schedules
            WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
              AND last_taken_status != 'confirmed'
            ORDER BY scheduled_time ASC, id ASC
            """,
            (elderly_id,),
        ).fetchall()
        if not rows:
            return False, None, (
                f"All of {elder_name}'s approved medicines are already taken today, so no reminder was sent."
                if lang == "english"
                else f"Bahut achhi baat hai — {elder_name} ki aaj ki saari approved dawaiyaan li ja chuki hain."
            )

        selected = [dict(r) for r in rows]
        if hint:
            matched = [m for m in selected if hint in m["medication_name"].lower()]
            if matched:
                selected = matched

        sent_names: list[str] = []
        for med in selected:
            mid = int(med["id"])
            mname = med["medication_name"]
            dosage = med["dosage"] or ""
            conn.execute(
                """
                INSERT INTO reminder_events (
                    elderly_id, item_type, item_id, item_title, item_meta,
                    due_date, scheduled_time, stage, status, snooze_count,
                    snooze_until, last_notified_at, escalated_at, created_at
                )
                VALUES (?, 'medicine', ?, ?, ?, ?, ?, 'due_1', 'active', 0, NULL, ?, NULL, ?)
                ON CONFLICT(item_type, item_id, due_date) DO UPDATE SET
                    stage = 'due_1',
                    status = 'active',
                    snooze_until = NULL,
                    last_notified_at = excluded.last_notified_at
                """,
                (elderly_id, mid, mname, dosage, today_str, med["scheduled_time"], now_iso, now_iso),
            )
            sent_names.append(mname)

        joined = ", ".join(sent_names[:3])
        notify_elder(
            conn,
            elderly_id=elderly_id,
            notif_type="reminder_missed",
            title=f"Medicine reminder: {joined}",
            message=f"{cg_first} sent a reminder for {joined}. Please take it and confirm.",
            related_table="reminder_events",
            related_record_id=int(selected[0]["id"]),
            created_at=now_iso,
        )
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=rea.REMINDER_AGENT_NAME,
            action_type="voice_missed_reminder_sent",
            summary=f"[{elder_name}] {cg_first} sent live reminder via voice for {joined}.",
            related_table="reminder_events",
            metadata={"elder_name": elder_name, "medicines": sent_names, "requires_approval": 0},
            created_at=now_iso,
        )
        conn.commit()
        reply = (
            f"Reminder sent to {elder_name} for {joined}."
            if lang == "english"
            else f"{elder_name} ko {joined} ka live reminder bhej diya hai — SAATHI par bhi dikhega."
        )
        return True, {"type": "send_missed_reminder", "label": f"Reminded: {joined}"}, reply

    if intent == "update_medicine_stock":
        from routes.pill_refill import update_medicine_stock as _do_refill  # noqa: PLC0415

        med_hint = str(params.get("medicine_name") or params.get("name") or "").strip()
        try:
            qty = int(params.get("quantity"))
        except (TypeError, ValueError):
            qty = 0
        if not med_hint or qty <= 0:
            return False, None, (
                "Which medicine and how many tablets should I update?"
                if lang == "english"
                else "Kaunsi dawai aur kitni tablets update karni hain?"
            )
        mode = "set" if str(params.get("mode") or "add").lower() == "set" else "add"
        res = _do_refill(
            conn,
            elderly_id=elderly_id,
            quantity=qty,
            mode=mode,
            medicine_name_hint=med_hint,
            actor_name=cg_first,
        )
        if not res.get("ok"):
            return False, None, res.get("error") or "Could not update stock."
        mname = res["medication_name"]
        new_total = res["stock_count"]
        reply = {
            "english": f"Done! I've updated {mname} stock to {new_total} tablets.",
            "hindi": f"हो गया! मैंने {mname} का स्टॉक अपडेट करके {new_total} गोलियाँ कर दिया है।",
            "hinglish": f"Done! Maine {mname} ka stock update karke {new_total} tablets kar diya hai.",
        }.get(lang, f"Done! Maine {mname} ka stock update karke {new_total} tablets kar diya hai.")
        return True, {"type": "update_medicine_stock", "label": f"{mname} · {new_total} left"}, reply

    return False, None, fallback_reply


@caregiver_voice_bp.post("/api/caregiver/voice/transcribe")
@login_required
@role_required("caregiver")
def api_caregiver_voice_transcribe():
    audio_file = request.files.get("audio")
    if audio_file is None:
        return jsonify({"ok": False, "error": "No audio file uploaded."}), 400
    file_bytes = audio_file.read()
    if len(file_bytes) > 12 * 1024 * 1024:
        return jsonify({"ok": False, "error": "Audio recording is too large."}), 413

    lang_hint = (request.form.get("language") or session.get("language_pref") or "hinglish").strip().lower()
    result = groq_client.transcribe_audio(
        file_bytes=file_bytes,
        filename=audio_file.filename or "caregiver_turn.webm",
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
        }
    ), 200


@caregiver_voice_bp.post("/api/caregiver/voice")
@login_required
@role_required("caregiver")
def api_caregiver_voice():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Request body must be valid JSON."}), 400

    message = str(payload.get("message") or "").strip()
    if not message:
        return jsonify({"ok": False, "error": "Please say or type a command first."}), 400

    conn = get_db()
    requested_elder = payload.get("elder_id") if "elder_id" in payload else payload.get("elderly_id")
    elderly_id, err_status, err_msg = get_authorized_elder_id(conn, requested_elder)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if elderly_id is None:
        return jsonify({"ok": False, "error": "Please register or select an elder first."}), 400
    if not caregiver_owns_elder(conn, int(session["user_id"]), elderly_id):
        return jsonify({"ok": False, "error": "Forbidden: not authorized for this elder."}), 403

    detected_lang = str(payload.get("detected_language") or "").strip().lower() or None
    req_lang = str(payload.get("language") or "").strip().lower()
    if req_lang in {"english", "hindi", "hinglish"}:
        # Strictly honor the caregiver's chosen language pill — NEVER flip Hindi/Hinglish to English!
        lang = req_lang
    else:
        fallback_lang = str(session.get("language_pref") or "hinglish").strip().lower()
        lang = detect_spoken_language(message, whisper_lang=detected_lang, fallback_lang=fallback_lang)

    history = payload.get("history") if isinstance(payload.get("history"), list) else []
    snapshot = _build_caregiver_snapshot(conn, elderly_id)
    elder_name = snapshot["active_elder"]["display_name"]

    system_prompt = _build_system_prompt(snapshot, lang)
    llm_res = groq_client.generate_reply(system_prompt, message[:600], history=history[-6:])

    if llm_res.get("ok"):
        parsed = _parse_json_dict(llm_res["content"])
    else:
        parsed = _fallback_parse(message, snapshot, lang)

    intent = str(parsed.get("intent") or "chat").strip().lower()
    if intent not in VALID_INTENTS:
        intent = "chat"
    params = parsed.get("params") if isinstance(parsed.get("params"), dict) else {}
    reply = str(parsed.get("reply") or "").strip()

    # Deterministic 1-shot delete safeguard: if user clearly asked to delete and LLM
    # hesitated (e.g. clarify/chat/wrong intent), route straight to delete intent.
    override_intent = _detect_explicit_delete_override(conn, elderly_id, message, intent)
    if override_intent:
        intent = override_intent
        if override_intent == "delete_medicine":
            params = {
                "name": str(params.get("name") or params.get("medication_name") or "").strip()
                or _extract_target_query(message),
                "id": params.get("id"),
            }
        else:
            params = {
                "title": str(
                    params.get("title") or params.get("doctor") or params.get("name") or ""
                ).strip()
                or _extract_target_query(message),
                "date": params.get("date"),
                "item_type": params.get("item_type"),
                "id": params.get("id"),
            }

    if intent == "query_status":
        # Safety guarantee: if asking which medicines were taken/pending today and the LLM
        # reply omitted the actual medicine names, fill in the exact verified SQLite list.
        low_msg = message.lower()
        asks_med_list = any(
            k in low_msg
            for k in ("dawai", "dava", "goli", "medicine", "medicines", "pill", "tablet", "दवाई", "दवा")
        ) and any(
            k in low_msg
            for k in ("kaun", "which", "li hai", "li hain", "taken", "took", "baaki", "baki", "pending", "remaining", "list", "bata", "कौन", "बाकी", "ली")
        )
        if asks_med_list:
            expected_names = [
                m["name"].lower()
                for m in (snapshot.get("today_medicines_taken") or []) + (snapshot.get("today_medicines_pending") or [])
            ]
            reply_low = reply.lower()
            if expected_names and not any(n in reply_low for n in expected_names):
                reply = _format_med_status_answer(snapshot, message, lang)

    try:
        mutated, action_executed, final_reply = _execute_intent(
            conn,
            elderly_id=elderly_id,
            caregiver_user_id=int(session["user_id"]),
            intent=intent,
            params=params,
            raw_message=message,
            lang=lang,
            elder_name=elder_name,
            fallback_reply=reply,
        )
    except sqlite3.Error as exc:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Database error: {exc}"}), 500

    return (
        jsonify(
            {
                "ok": True,
                "intent": intent,
                "params": params,
                "reply": final_reply or reply or "Done!",
                "reply_language": TO_SHORT_LANG.get(lang, "hinglish"),
                "language": lang,
                "action_executed": action_executed,
                "mutated": mutated,
                "refresh_dashboard": mutated,
                "elder_id": elderly_id,
                "elder_name": elder_name,
            }
        ),
        200,
    )
