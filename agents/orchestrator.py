"""Master Orchestrator — Triple-Lock Anti-False-Confirmation & Multilingual Routing.

Active agents coordinated here:
- Agent 1: voice_companion_agent (Groq LLM conversational replies + strict JSON classification)
- Agent 2: medication_agent (confirm/skip approved doses + caregiver skip alert)
- Agent 3: routine_agent (complete pending tasks + save caregiver-approval drafts)
- Agent 6: emergency_agent (100% deterministic SOS detection & urgent alert)

Triple-Lock Anti-False-Confirmation Engine:
- Lock 1: LLM structured JSON classification at temperature=0.2 requiring
          explicit `is_past_completed_action: true` for completed actions.
- Lock 2: Deterministic future / intention / delay / negation regex & phrase guard
          hard-blocks phrases like "Main medicine 5 min mein lunga" or "I will take it soon".
- Lock 3: Pre-write gate verifies `!is_future_or_negated` AND explicit past-tense proof
          before calling medication_agent.record_response(..., 'confirmed') or
          routine_agent.complete_task(...).
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

from agents import (
    emergency_agent,
    medication_agent,
    routine_agent,
    voice_companion_agent,
)
from agents.prompts import TO_SHORT_LANG, detect_spoken_language
from agents.voice_companion_agent import (
    VOICE_AGENT_NAME,
    build_time_greeting,
    clean_spoken_text,
)
from services.audit_logger import log_agent_action
from services.auth_helpers import derive_friendly_name

VALID_INTENTS = frozenset(
    {
        "medicine_confirm",
        "medicine_intent_later",
        "medicine_skip",
        "medicine_query",
        "notify_caregiver_refill",
        "task_complete",
        "task_intent_later",
        "schedule_draft",
        "schedule_query",
        "casual_chat",
        "medical_safety_refusal",
        "emergency_hint",
    }
)
VALID_ACTIONS = frozenset({None, "open_medicines", "notify_caregiver"})

_MED_SAFETY_KEYWORDS = (
    "double dose", "two tablets", "extra tablet", "change my dose",
    "should i take", "diagnose", "prescribe", "overdose", "stop taking",
    "do goli", "extra goli", "dose badha", "dose kam", "खुराक", "दो गोली",
)
_MED_WORDS = (
    "dawai", "dava", "goli", "tablet", "medicine", "meds", "pill", "dose", "capsule",
    "syrup", "vitamin", "दवा", "दवाई", "गोली",
)
# Lock 2: Future / intention / delay / negation markers -> NEVER mark as taken/completed!
_FUTURE_OR_NEGATED_PHRASES = (
    "lunga", "lungi", "loonga", "loongi", "lenge", "le lunga", "le lungi",
    "khaunga", "khaungi", "kha lunga", "kha lungi", "piyunga", "piyungi",
    "karunga", "karungi", "kar lunga", "kar lungi", "karenge",
    "baad mein", "baad me", "thodi der", "kuch der", "der mein", "der me",
    "min mein", "min me", "minute mein", "minutes mein", "ghante mein",
    "abhi nahi", "abhi nahin", "nahi li", "nahin li", "nahi khayi", "nahi khai",
    "nahi pi", "nahi ki", "abhi leni hai", "lena hai", "leni hai", "khani hai",
    "will take", "i'll take", "ill take", "going to take", "gonna take",
    "about to take", "plan to take", "take it later", "take soon",
    "will do", "i'll do", "going to do", "gonna do",
    "not yet", "haven't taken", "havent taken", "didn't take", "did not take",
    "not taken", "haven't done", "didn't do", "not done", "in a bit", "shortly",
    "after 5", "after 10", "in 5", "in 10", "in 15", "in 20", "in 30",
    "लूंगा", "लूंगी", "लेंगे", "ले लूंगा", "ले लूंगी", "खाऊंगा", "खाऊंगी",
    "पीऊंगा", "पीऊंगी", "करूंगा", "करूंगी", "मिनट में", "थोड़ी देर", "बाद में",
    "अभी नहीं", "नहीं ली", "नहीं खाई", "नहीं पी", "नहीं की", "लेनी है", "खानी है", "घंटे में",
)
_FUTURE_MIN_RE = re.compile(r"\b\d+\s*(min|mins|minute|minutes|hr|hrs|hour|hours|ghante)\b", re.IGNORECASE)

# Refill / out-of-stock / inform-caregiver guard -> ALWAYS checked BEFORE medicine_confirm!
_REFILL_OR_OUT_OF_STOCK_PHRASES = (
    "khatam", "khatm", "khtm", "nahi bachi", "nhi bachi", "kam bachi",
    "stock", "refill", "bhej", "bhejo", "manga", "mangao", "la do",
    "bata do", "batao", "btao", "bol do", "finished", "over", "empty",
    "out of stock", "run out", "running low", "tell alhaj", "inform",
    "खत्म", "ख़त्म", "नहीं बची", "कम बची", "स्टॉक", "रिफ़िल", "भेज", "मंगा", "ला दो",
    "बता दो", "बताओ", "बोल दो",
)


def is_refill_or_out_of_stock_utterance(text: str) -> bool:
    """True if the elder is reporting out-of-stock/low-stock or asking to notify caregiver for refill."""
    low = (text or "").lower().strip()
    if not low:
        return False
    if any(p in low for p in _REFILL_OR_OUT_OF_STOCK_PHRASES):
        return True
    if re.search(r"\btell\s+[a-z]+\b", low) and any(w in low for w in _MED_WORDS):
        return True
    return False


_CONFIRM_WORDS = (
    "le li", "leli", "le liya", "leliya", "li hai", "liya hai",
    "kha li", "khali", "kha liya", "khaliya", "khayi hai", "khai hai",
    "pi li", "pili", "pi liya", "piliya", "peeli", "peeliya", "pee li",
    "done", "taken", "took", "took it", "took that", "already took",
    "completed", "complete", "swallowed", "i took", "have taken", "i had my",
    "had my medicine", "maine le", "maine kha", "maine pi", "haan le", "yes took",
    "ले ली", "ले लिया", "खा ली", "खा लिया", "पी ली", "पी लिया",
)
# Task-only completion words (excluded from medicine_confirm to prevent "khatam ho gayi" collisions!)
_TASK_DONE_WORDS = (
    "kar li", "kar liya", "karli", "ho gayi", "ho gaya", "ho gya", "hogaya", "hogayi",
    "कर ली", "कर लिया", "हो गई", "हो गया",
)
_SKIP_WORDS = (
    "skip", "nahi khani", "nahi leni", "chhod", "miss",
    "not taking", "won't take", "skipping",
    "छोड़", "नहीं खानी", "नहीं लेनी",
)
_MED_QUERY_PHRASES = (
    "what medicine", "which medicine", "medicines left", "medicine left",
    "pill left", "pills left", "medicine remaining", "medicines remaining",
    "next medicine", "remaining medicine", "left today", "due today",
    "which pill", "what pill", "what tablet", "which tablet",
    "kaunsi dawai", "kaun si dawai", "kaunsi goli", "kaun si goli",
    "dawai baaki", "dawai baki", "goli baaki", "goli baki",
    "agli dawai", "agli goli", "kya dawai", "kitni dawai",
    "dawai kab", "medicine kab", "tablet kab", "pending medicine",
    "कौन सी दवा", "कौनसी दवा", "दवाई बाकी", "दवा बाकी", "अगली दवा", "गोली बाकी",
    "दवाई कब", "कितनी दवा", "कौन सी गोली",
)
_TASK_WORDS = (
    "walk", "yoga", "exercise", "kasrat", "pranayam", "terrace", "park", "task", "kaam",
    "tahal", "sair", "water", "paani", "pani", "breakfast", "nashta", "chai",
    "वॉक", "टहल", "योग", "कसरत", "प्राणायाम", "काम", "सैर", "पानी", "नाश्ता",
)
_DRAFT_APPT_WORDS = (
    "doctor", "dr.", "dr ", "appointment", "clinic", "hospital", "checkup", "डॉक्टर", "अपॉइंटमेंट",
)
_DRAFT_TRIGGER_WORDS = (
    "remind", "reminder", "jaana hai", "jana hai", "schedule", "add", "book",
    "yaad dila", "बुक", "जाना है", "याद दिला", "रिमाइंडर",
)


def is_future_or_negated_utterance(text: str) -> bool:
    """Lock 2: True if utterance expresses future intent, delay, or negation."""
    low = (text or "").lower().strip()
    if not low:
        return False
    if any(phrase in low for phrase in _FUTURE_OR_NEGATED_PHRASES):
        return True
    if _FUTURE_MIN_RE.search(low) and not any(w in low for w in ("ago", "pehle", "पहले")):
        return True
    return False


def _last_assistant_message(history: list[dict[str, str]] | None) -> str:
    if not isinstance(history, list):
        return ""
    for item in reversed(history):
        if isinstance(item, dict) and str(item.get("role", "")).lower() == "assistant":
            return str(item.get("content", "")).strip()
    return ""


def fetch_care_context(conn: sqlite3.Connection, elderly_id: int) -> dict[str, Any]:
    """Load real, live household data strictly scoped to elderly_id."""
    now_ist = datetime.now(IST)
    today_ist = now_ist.date().isoformat()

    med_rows = conn.execute(
        """
        SELECT id, medication_name, dosage, purpose, scheduled_time, scheduled_time_label,
               instructions, instructions_hi, instructions_hinglish,
               last_taken_status, last_taken_at
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
        ORDER BY scheduled_time ASC, id ASC
        """,
        (elderly_id,),
    ).fetchall()
    medicines = [dict(r) for r in med_rows]

    missed_med_ids: set[int] = set()
    try:
        rem_rows = conn.execute(
            """
            SELECT item_id FROM reminder_events
            WHERE elderly_id = ? AND item_type = 'medicine' AND due_date = ?
              AND (status = 'missed' OR stage = 'escalated_caregiver')
            """,
            (elderly_id, today_ist),
        ).fetchall()
        missed_med_ids = {int(r["item_id"]) for r in rem_rows}
    except sqlite3.Error:
        missed_med_ids = set()

    for m in medicines:
        raw_status = m["last_taken_status"]
        if raw_status == "confirmed":
            m["display_status"] = "taken"
        elif raw_status == "skipped" or int(m["id"]) in missed_med_ids:
            m["display_status"] = "missed"
        else:
            m["display_status"] = "pending"

    cg_row = conn.execute(
        """
        SELECT u.id AS user_id, u.full_name, COALESCE(c.relationship, 'Primary Caregiver') AS relationship
        FROM elderly_profiles ep
        LEFT JOIN caregivers c ON c.elderly_id = ep.id AND c.is_primary = 1
        LEFT JOIN users u ON u.id = COALESCE(c.user_id, ep.primary_caregiver_id)
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    cg_uid = int(cg_row["user_id"]) if cg_row and cg_row["user_id"] else None
    cg_name = cg_row["full_name"] if cg_row and cg_row["full_name"] else "Caregiver"
    cg_rel = cg_row["relationship"] if cg_row else "Primary Caregiver"

    tasks = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, title, due_at, status FROM tasks
            WHERE elderly_id = ? AND status IN ('pending', 'in_progress', 'completed')
            ORDER BY CASE WHEN status = 'completed' THEN 1 ELSE 0 END, due_at ASC
            LIMIT 8
            """,
            (elderly_id,),
        ).fetchall()
    ]
    appointments = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, doctor_name, specialty, clinic_name, appointment_at, notes
            FROM appointments
            WHERE elderly_id = ? AND status IN ('scheduled', 'confirmed', 'rescheduled')
            ORDER BY appointment_at ASC LIMIT 5
            """,
            (elderly_id,),
        ).fetchall()
    ]

    active_sos_row = conn.execute(
        """
        SELECT status, message, triggered_at FROM emergency_alerts
        WHERE elderly_id = ? AND status IN ('active', 'acknowledged')
        ORDER BY triggered_at DESC, id DESC LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    sos_status = (
        {
            "status": active_sos_row["status"],
            "message": active_sos_row["message"],
            "triggered_at": active_sos_row["triggered_at"],
        }
        if active_sos_row
        else {"status": "none"}
    )

    note_row = conn.execute(
        """
        SELECT title, message, created_at FROM notifications
        WHERE elderly_id = ? AND recipient_role = 'elderly'
          AND notif_type IN ('caregiver_note', 'draft_approved', 'task_assigned', 'medicine_added')
        ORDER BY id DESC LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    latest_caregiver_note = (
        {
            "title": note_row["title"],
            "message": note_row["message"],
            "created_at": note_row["created_at"],
        }
        if note_row
        else None
    )

    handover_row = conn.execute(
        """
        SELECT summary, next_actions, status, handed_over_at FROM caregiver_handovers
        WHERE elderly_id = ?
        ORDER BY id DESC LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    latest_handover = (
        {
            "summary": handover_row["summary"],
            "next_actions": handover_row["next_actions"],
            "status": handover_row["status"],
            "handed_over_at": handover_row["handed_over_at"],
        }
        if handover_row
        else None
    )

    return {
        "ist_datetime": {
            "date": today_ist,
            "day": now_ist.strftime("%A"),
            "time": now_ist.strftime("%I:%M %p"),
            "timezone": "IST",
        },
        "medicines": medicines,
        "summary": {
            "total": len(medicines),
            "taken": sum(1 for m in medicines if m["last_taken_status"] == "confirmed"),
            "remaining": sum(1 for m in medicines if m["last_taken_status"] == "unconfirmed"),
            "skipped": sum(1 for m in medicines if m["last_taken_status"] == "skipped"),
        },
        "primary_caregiver": {
            "user_id": cg_uid,
            "full_name": cg_name,
            "first_name": cg_name.split()[0],
            "relationship": cg_rel,
        },
        "tasks": tasks,
        "appointments": appointments,
        "sos_status": sos_status,
        "latest_caregiver_note": latest_caregiver_note,
        "latest_handover": latest_handover,
    }


def _detect_direct_intent(user_message: str, last_assistant_text: str = "") -> dict[str, Any] | None:
    low = (user_message or "").lower().strip()
    if not low:
        return None
    if emergency_agent.is_emergency_utterance(low):
        return {"intent": "emergency_hint"}
    if any(k in low for k in _MED_SAFETY_KEYWORDS):
        return {"intent": "medical_safety_refusal"}

    is_question = "?" in low or any(
        w in low for w in ("kab ", "when ", "what ", "which ", "kaun ", "kaunsi ", "kitni ", "how many", "left", "baaki", "baki", "remaining", "बाकी", "कब", "कौन")
    )

    # 0. STRICT PRIORITY: Refill / Out-of-Stock / Inform Caregiver MUST run BEFORE medicine_confirm!
    is_refill = is_refill_or_out_of_stock_utterance(low)
    if is_refill and not is_question:
        return {"intent": "notify_caregiver_refill", "is_past_completed_action": False}

    # 1. Explicit "what medicine is left?" query -> instant SQLite answer
    if any(p in low for p in _MED_QUERY_PHRASES):
        return {"intent": "medicine_query"}

    has_med = any(k in low for k in _MED_WORDS)
    has_task = any(k in low for k in _TASK_WORDS)
    has_skip = any(k in low for k in _SKIP_WORDS)
    is_future_neg = is_future_or_negated_utterance(low)

    last_low = (last_assistant_text or "").lower()
    assistant_just_talked_med = any(k in last_low for k in _MED_WORDS) or any(
        w in last_low for w in ("medicine", "dawai", "baaki", "left", "taken", "दवाई", "दवा")
    )

    # 2. LOCK 2: Explicit future / delay / negation -> NEVER confirm or skip unless explicit skip
    if is_future_neg and not is_question:
        if has_med and any(k in low for k in ("skip", "छोड़")):
            return {"intent": "medicine_skip"}
        if has_med or assistant_just_talked_med or any(p in low for p in ("nahi li", "nahin li", "nahi khayi", "nahi khai", "नहीं ली", "नहीं खाई")):
            return {"intent": "medicine_intent_later", "is_past_completed_action": False}
        if has_task:
            return {"intent": "task_intent_later", "is_past_completed_action": False}

    # 3. Draft task / doctor visit triggers
    if any(k in low for k in _DRAFT_TRIGGER_WORDS) and not is_question:
        return {
            "intent": "schedule_draft",
            "draft_kind": "appointment" if any(k in low for k in _DRAFT_APPT_WORDS) else "task",
        }
    if any(k in low for k in _DRAFT_APPT_WORDS) and any(w in low for w in ("kal", "tomorrow", "subah", "shaam", "baje", "am", "pm")) and not is_question:
        return {"intent": "schedule_draft", "draft_kind": "appointment"}

    # 4. Explicit skip (when NOT a calm "I'll take it in 5 min")
    if (has_med or assistant_just_talked_med) and has_skip and not is_question:
        return {"intent": "medicine_skip"}

    # 5. Strictly past-tense consumption confirmations (blocked by BOTH Lock 2 future guard AND refill guard!)
    has_confirm = any(k in low for k in _CONFIRM_WORDS)
    if has_med and has_confirm and not is_question and not is_future_neg and not is_refill:
        return {"intent": "medicine_confirm", "is_past_completed_action": True}

    if assistant_just_talked_med and has_confirm and not has_task and not is_question and not is_future_neg and not is_refill:
        return {"intent": "medicine_confirm", "is_past_completed_action": True}

    has_done = has_confirm or any(k in low for k in _TASK_DONE_WORDS)
    if has_task and has_done and not is_question and not is_future_neg and not is_refill:
        return {"intent": "task_complete", "is_past_completed_action": True}
    return None


def _intent_later_reply(lang: str, friendly_name: str, is_task: bool = False) -> str:
    if is_task:
        return {
            "english": f"No problem, {friendly_name}. I haven't marked it done yet — just tell me once you finish.",
            "hindi": f"कोई बात नहीं {friendly_name}। मैंने अभी पूरा दर्ज नहीं किया है, हो जाने पर बता दीजिएगा।",
            "hinglish": f"Theek hai {friendly_name}, maine abhi complete mark nahi kiya hai. Ho jaane ke baad bata dijiyega.",
        }[lang]
    return {
        "english": f"Of course, {friendly_name}. I haven't marked it taken yet — just let me know after you take it.",
        "hindi": f"ठीक है {friendly_name}। मैंने अभी दवाई को लिया हुआ दर्ज नहीं किया है, ले लेने के बाद बता दीजिएगा।",
        "hinglish": f"Theek hai {friendly_name}, maine abhi taken mark nahi kiya hai. Jab le lein, mujhe bata dijiyega.",
    }[lang]


def _confirmation_reply(lang: str, friendly_name: str, intent: str, item_name: str, cg_first: str) -> str:
    if intent == "medicine_confirm":
        return {
            "english": f"Wonderful, {friendly_name}! I've marked your {item_name} as taken for today.",
            "hindi": f"बहुत बढ़िया {friendly_name}! मैंने आपकी {item_name} को ले लिया दर्ज कर दिया है।",
            "hinglish": f"Bahut badhiya {friendly_name}! Maine aapki {item_name} taken mark kar di hai.",
        }[lang]
    if intent == "medicine_skip":
        return {
            "english": f"Okay, {friendly_name}. I have marked {item_name} as skipped and informed {cg_first}.",
            "hindi": f"ठीक है {friendly_name}। मैंने {item_name} को छोड़ दिया दर्ज करके {cg_first} को सूचित कर दिया है।",
            "hinglish": f"Theek hai {friendly_name}. Maine {item_name} skip mark karke {cg_first} ko inform kar diya hai.",
        }[lang]
    if intent == "task_complete":
        return {
            "english": f"Well done, {friendly_name}! I've marked {item_name} as complete.",
            "hindi": f"शाबाश {friendly_name}! मैंने {item_name} को पूरा दर्ज कर दिया है।",
            "hinglish": f"Shabash {friendly_name}, maine {item_name} complete mark kar diya hai.",
        }[lang]
    return {
        "english": f"Sure, {friendly_name}. I saved that as a draft and sent it to {cg_first} for approval.",
        "hindi": f"जी {friendly_name}। मैंने इसे ड्राफ्ट में सेव करके {cg_first} को मंजूरी के लिए भेज दिया है।",
        "hinglish": f"Ji {friendly_name}. Maine ise draft save karke {cg_first} ko approval ke liye bhej diya hai.",
    }[lang]


def run_voice_turn(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    full_name: str,
    user_message: str,
    language_pref: str = "hinglish",
    detected_language: str | None = None,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Route a voice turn with dynamic language mirroring and triple-lock safety."""
    fallback_lang = language_pref if language_pref in {"english", "hindi", "hinglish"} else "hinglish"
    lang = detect_spoken_language(
        user_message,
        whisper_lang=detected_language,
        fallback_lang=fallback_lang,
    )
    reply_lang_short = TO_SHORT_LANG.get(lang, "hinglish")
    friendly_name = derive_friendly_name(full_name, lang)
    context = fetch_care_context(conn, elderly_id)
    cg = context["primary_caregiver"]
    elder_display = conn.execute(
        "SELECT display_name FROM elderly_profiles WHERE id = ?", (elderly_id,)
    ).fetchone()["display_name"]

    last_assistant_text = _last_assistant_message(history)
    is_future_neg = is_future_or_negated_utterance(user_message)
    direct = _detect_direct_intent(user_message, last_assistant_text=last_assistant_text)

    # 1. Deterministic Emergency Escalation (Agent 6 — NO LLM)
    if direct and direct["intent"] == "emergency_hint":
        em = emergency_agent.trigger_emergency_hint(
            conn,
            elderly_id=elderly_id,
            caregiver_user_id=cg["user_id"],
            elder_display=elder_display,
            friendly_name=friendly_name,
            caregiver_first=cg["first_name"],
            language_pref=lang,
            raw_text=user_message,
        )
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=VOICE_AGENT_NAME,
            action_type="emergency_hint",
            summary=f"[{elder_display}] \"{user_message[:120]}\" → \"{em['reply'][:150]}\"",
            related_table="users",
            metadata={
                "elder_name": elder_display,
                "intent": "emergency_hint",
                "requires_approval": 1,
                "language": lang,
            },
            status="escalated",
        )
        conn.commit()
        return {
            "ok": True,
            **em,
            "friendly_name": friendly_name,
            "response_lang": lang,
            "reply_language": reply_lang_short,
            "fallback": False,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }

    # 2. Deterministic Medical Safety Refusal
    if direct and direct["intent"] == "medical_safety_refusal":
        reply = {
            "english": f"{friendly_name}, I cannot advise on changing or doubling a dose. Please ask your doctor or {cg['first_name']} first.",
            "hindi": f"{friendly_name}, मैं दवा की खुराक बदलने की सलाह नहीं दे सकता। कृपया अपने डॉक्टर या {cg['first_name']} से पूछिए।",
            "hinglish": f"{friendly_name}, main dose badalne ya extra goli ki salah nahi de sakta. Please apne doctor ya {cg['first_name']} se baat kijiye.",
        }[lang]
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=VOICE_AGENT_NAME,
            action_type="medical_safety_refusal",
            summary=f"[{elder_display}] \"{user_message[:120]}\" → \"{reply[:150]}\"",
            related_table="users",
            metadata={
                "elder_name": elder_display,
                "intent": "medical_safety_refusal",
                "requires_approval": 1,
                "language": lang,
            },
            status="escalated",
        )
        conn.commit()
        return {
            "ok": True,
            "reply": reply,
            "intent": "medical_safety_refusal",
            "action_performed": None,
            "suggested_action": "notify_caregiver",
            "friendly_name": friendly_name,
            "response_lang": lang,
            "reply_language": reply_lang_short,
            "requires_approval": True,
            "fallback": False,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }

    # 3. Deterministic Future/Later Guard & Instant SQLite Medicine Query
    action_performed: dict[str, str] | None = None
    suggested_action: str | None = None
    med_hint: str | None = None
    task_hint: str | None = None
    draft_kind = direct.get("draft_kind", "task") if direct else "task"
    intent = direct["intent"] if direct else "casual_chat"
    is_past_completed = bool(direct.get("is_past_completed_action", False)) if direct else False
    reply_text = ""
    used_fallback = False
    error_code: str | None = None
    notice: str | None = None
    model_used = "local-action-engine"

    if direct and direct["intent"] == "medicine_intent_later":
        reply_text = _intent_later_reply(lang, friendly_name, is_task=False)
    elif direct and direct["intent"] == "task_intent_later":
        reply_text = _intent_later_reply(lang, friendly_name, is_task=True)
    elif direct and direct["intent"] == "medicine_query":
        reply_text = medication_agent.format_remaining_medicines_reply(
            context["medicines"], friendly_name, lang
        )
        suggested_action = "open_medicines" if context["summary"]["remaining"] > 0 else None
    elif not direct:
        vc_res = voice_companion_agent.respond(
            friendly_name=friendly_name,
            full_name=full_name,
            language_pref=lang,
            context=context,
            user_message=user_message,
            history=history,
        )
        if vc_res.get("ok"):
            reply_text = vc_res["reply"]
            intent = vc_res["intent"]
            med_hint = vc_res.get("medicine_hint")
            task_hint = vc_res.get("task_hint")
            is_past_completed = vc_res.get("is_past_completed_action") is True
            if vc_res.get("reply_language") in {"hi", "hinglish", "en"}:
                reply_lang_short = vc_res["reply_language"]
            model_used = vc_res.get("model", "groq")
        else:
            used_fallback = True
            error_code = vc_res.get("error_code")
            notice = vc_res.get("error")
            model_used = "local-fallback"

    # 4. LOCK 3 — Strict Past-Tense & Anti-Refill Pre-Write Gate!
    is_refill_msg = is_refill_or_out_of_stock_utterance(user_message)
    if intent == "medicine_confirm" and is_refill_msg:
        intent = "notify_caregiver_refill"
        action_performed = None

    if intent == "medicine_confirm" and (is_future_neg or not is_past_completed):
        intent = "medicine_intent_later"
        action_performed = None
        reply_text = _intent_later_reply(lang, friendly_name, is_task=False)

    if intent == "task_complete" and (is_future_neg or not is_past_completed):
        intent = "task_intent_later"
        action_performed = None
        reply_text = _intent_later_reply(lang, friendly_name, is_task=True)

    # 5. Dispatch Verified DB Actions to Refill, Agent 2 (Medication), or Agent 3 (Routine)
    if intent == "notify_caregiver_refill":
        from services.notifier import notify_all_caregivers  # noqa: PLC0415

        matched_med = medication_agent.find_matching_medicine(
            conn,
            elderly_id,
            user_message,
            hint_name=med_hint,
            last_assistant_text=last_assistant_text,
            prefer_unconfirmed=False,
        )
        cg_first = cg["first_name"]
        now_iso = datetime.now(IST).isoformat(timespec="seconds")
        if matched_med:
            mid = int(matched_med["id"])
            mname = matched_med["medication_name"]
            # NEVER modify last_taken_status — only flag refill_alerted & notify caregivers!
            conn.execute(
                "UPDATE medication_schedules SET refill_alerted = 1, updated_at = ? WHERE id = ?",
                (now_iso, mid),
            )
            notify_all_caregivers(
                conn,
                elderly_id=elderly_id,
                notification_type="medication_reminder",
                notif_type="refill_request",
                title=f"Refill needed: {mname}",
                message=f"{elder_display} reported {mname} is finished / running low and requested a refill.",
                priority="high",
                related_table="medication_schedules",
                related_record_id=mid,
                created_at=now_iso,
            )
            log_agent_action(
                conn,
                elderly_id=elderly_id,
                agent_name="Smart Pill Refill Agent",
                action_type="notify_caregiver_refill",
                summary=f"[{elder_display}] Voice refill request sent to caregivers for {mname} (taken status unchanged).",
                related_table="medication_schedules",
                related_record_id=mid,
                metadata={"elder_name": elder_display, "medication_name": mname},
                status="escalated",
            )
            conn.commit()
            action_performed = {"type": "notify_caregiver_refill", "label": f"Refill alert sent · {mname}"}
            reply_text = {
                "english": f"Sure, I've informed {cg_first} that your {mname} is finished and asked them to send a refill soon. I have not marked it as taken.",
                "hindi": f"जी, मैंने {cg_first} को बता दिया है कि आपकी {mname} खत्म हो गई है और जल्दी भेज दें। मैंने इसे लिया हुआ दर्ज नहीं किया है।",
                "hinglish": f"Ji, maine {cg_first} ko bata diya hai ki aapki {mname} khatam ho gayi hai aur jaldi bhej dein. Maine ise taken mark nahi kiya hai.",
            }[lang]
        else:
            notify_all_caregivers(
                conn,
                elderly_id=elderly_id,
                notification_type="medication_reminder",
                notif_type="refill_request",
                title=f"Medicine refill request from {elder_display}",
                message=f"{elder_display} said: \"{user_message[:140]}\"",
                priority="high",
                created_at=now_iso,
            )
            conn.commit()
            action_performed = {"type": "notify_caregiver_refill", "label": f"Refill alert sent to {cg_first}"}
            reply_text = {
                "english": f"Sure, I've informed {cg_first} about your medicine refill request. I have not marked any dose as taken.",
                "hindi": f"जी, मैंने {cg_first} को आपकी दवाई रिफ़िल के लिए बता दिया है। मैंने किसी दवाई को लिया हुआ दर्ज नहीं किया है।",
                "hinglish": f"Ji, maine {cg_first} ko bata diya hai ki dawai khatam ho gayi hai aur jaldi bhej dein. Maine ise taken mark nahi kiya hai.",
            }[lang]

    elif intent in {"medicine_confirm", "medicine_skip"}:
        med = medication_agent.find_matching_medicine(
            conn,
            elderly_id,
            user_message,
            hint_name=med_hint,
            last_assistant_text=last_assistant_text,
            prefer_unconfirmed=True,
        )
        if med:
            res = medication_agent.record_response(
                conn,
                med["id"],
                "confirmed" if intent == "medicine_confirm" else "skipped",
                elderly_id=elderly_id,
                actor_name=friendly_name,
                source="voice",
            )
            if res.get("ok"):
                action_performed = res["action_performed"]
                reply_text = _confirmation_reply(
                    lang, friendly_name, intent, med["medication_name"], res["primary_caregiver_first"]
                )
        else:
            reply_text = {
                "english": f"{friendly_name}, no approved medicines have been added yet.",
                "hindi": f"{friendly_name}, अभी कोई दवाई जोड़ी नहीं गई है।",
                "hinglish": f"{friendly_name}, abhi koi dawai add nahi hui hai.",
            }[lang]

    elif intent == "task_complete":
        task = routine_agent.find_matching_task(conn, elderly_id, user_message, hint_title=task_hint)
        if task:
            res = routine_agent.complete_task(
                conn, task["id"], elderly_id=elderly_id, actor_name=friendly_name
            )
            if res.get("ok"):
                action_performed = res["action_performed"]
                reply_text = _confirmation_reply(lang, friendly_name, "task_complete", task["title"], cg["first_name"])
        else:
            reply_text = {
                "english": f"{friendly_name}, there are no pending tasks right now.",
                "hindi": f"{friendly_name}, अभी कोई बाकी काम नहीं है।",
                "hinglish": f"{friendly_name}, abhi koi pending task nahi hai.",
            }[lang]

    elif intent == "schedule_draft":
        draft_title = task_hint or med_hint or user_message
        res = routine_agent.create_draft_item(
            conn,
            elderly_id=elderly_id,
            kind=draft_kind,
            title=draft_title,
            raw_text=user_message,
            friendly_name=friendly_name,
            language_pref=lang,
        )
        if res.get("ok"):
            action_performed = res["action_performed"]
            reply_text = res.get("reply") or _confirmation_reply(
                lang, friendly_name, "schedule_draft", draft_title, res["primary_caregiver_first"]
            )

    # 6. Localized Fallback if Groq failed on a non-action turn
    if not reply_text:
        if any(k in user_message.lower() for k in _MED_WORDS):
            reply_text = medication_agent.format_remaining_medicines_reply(
                context["medicines"], friendly_name, lang
            )
            intent = "medicine_query"
            suggested_action = "open_medicines" if context["summary"]["remaining"] > 0 else None
        elif error_code == "rate_limit":
            reply_text = {
                "english": f"{friendly_name}, give me just a moment and ask again.",
                "hindi": f"{friendly_name}, कृपया एक पल रुकिए और फिर से पूछिए।",
                "hinglish": f"{friendly_name}, bas ek pal rukiye aur phir se puchiye.",
            }[lang]
        else:
            reply_text = {
                "english": f"I am right here with you, {friendly_name}. How can I help?",
                "hindi": f"मैं आपके साथ हूँ, {friendly_name}। बताइए, मैं आपकी कैसे मदद करूँ?",
                "hinglish": f"Main yahin hoon aapke saath, {friendly_name}. Bataiye, kya madad karoon?",
            }[lang]

    if intent not in VALID_INTENTS:
        intent = "casual_chat"
    if suggested_action not in VALID_ACTIONS:
        suggested_action = None

    reply_text = clean_spoken_text(reply_text)
    requires_approval = 1 if intent in {"medical_safety_refusal", "emergency_hint", "schedule_draft"} else 0

    if action_performed is None:
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=VOICE_AGENT_NAME,
            action_type=intent,
            summary=f"[{elder_display}] \"{user_message[:120]}\" → \"{reply_text[:150]}\"",
            related_table="users",
            metadata={
                "elder_name": elder_display,
                "intent": intent,
                "requires_approval": requires_approval,
                "language": lang,
                "reply_language": reply_lang_short,
                "is_past_completed_action": is_past_completed,
                "future_guard_blocked": is_future_neg,
                "model": model_used,
                "fallback": used_fallback,
            },
            status="escalated" if requires_approval else "completed",
        )
        conn.commit()

    return {
        "ok": True,
        "reply": reply_text,
        "intent": intent,
        "action_performed": action_performed,
        "suggested_action": suggested_action,
        "friendly_name": friendly_name,
        "response_lang": lang,
        "reply_language": reply_lang_short,
        "is_past_completed_action": is_past_completed,
        "requires_approval": bool(requires_approval),
        "fallback": used_fallback,
        "error_code": error_code,
        "notice": notice,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
