"""Agent 3 (ACTIVE) — Routine & Schedule Agent (Groq LLM extraction + SQLite).

Handles:
- Extracting structured task/appointment drafts from natural English, Hindi, or
  Hinglish speech using agents/groq_client.py (with deterministic fallback).
- Saving drafts with status='draft' and notifying the primary caregiver.
- Completing pending daily routine tasks via voice or tap.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from agents import groq_client
from agents.reminder_escalation_agent import close_reminder_for_item
from services.audit_logger import log_agent_action
from services.notifier import notify_caregiver

IST = ZoneInfo("Asia/Kolkata")
ROUTINE_AGENT_NAME = "Routine & Schedule Agent"

_TASK_SYNONYMS: dict[str, tuple[str, ...]] = {
    "walk": ("walk", "terrace", "park", "gali", "tahal", "वॉक", "टहल", "सैर"),
    "yoga": ("yoga", "exercise", "stretch", "pranayam", "योग", "कसरत"),
    "water": ("water", "paani", "hydrate", "पानी"),
    "call": ("call", "phone", "baat", "कॉल", "फ़ोन", "फोन"),
    "glucometer": ("glucometer", "strips", "sugar check", "test"),
}


def _now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _get_primary_caregiver(
    conn: sqlite3.Connection, elderly_id: int
) -> tuple[int | None, str, str]:
    row = conn.execute(
        """
        SELECT u.id AS user_id, u.full_name, ep.display_name
        FROM elderly_profiles ep
        LEFT JOIN caregivers c ON c.elderly_id = ep.id AND c.is_primary = 1
        LEFT JOIN users u ON u.id = COALESCE(c.user_id, ep.primary_caregiver_id)
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    if not row:
        return None, "Caregiver", "Elder"
    full = row["full_name"] or "Caregiver"
    return (
        int(row["user_id"]) if row["user_id"] else None,
        full.split()[0],
        row["display_name"] or "Elder",
    )


def find_matching_task(
    conn: sqlite3.Connection,
    elderly_id: int,
    text: str,
    *,
    hint_title: str | None = None,
) -> dict[str, Any] | None:
    """Find a pending (non-draft) task matching the elder's utterance."""
    rows = conn.execute(
        """
        SELECT id, elderly_id, title, description, category, due_at, status
        FROM tasks
        WHERE elderly_id = ? AND status IN ('pending', 'in_progress')
        ORDER BY due_at ASC, id ASC
        """,
        (elderly_id,),
    ).fetchall()
    if not rows:
        return None

    tasks = [dict(r) for r in rows]
    combined = f"{hint_title or ''} {text or ''}".lower().strip()

    best_task: dict[str, Any] | None = None
    best_score = 0
    user_words = {w for w in re.findall(r"[a-zA-Z\u0900-\u097F]{3,}", combined)}
    for t in tasks:
        t_low = t["title"].lower()
        t_words = {w for w in re.findall(r"[a-zA-Z\u0900-\u097F]{3,}", t_low)}
        score = len(user_words & t_words)
        for key, syns in _TASK_SYNONYMS.items():
            if key in t_low and any(s in combined for s in syns):
                score += 2
        if score > best_score:
            best_score = score
            best_task = t

    if best_task and best_score > 0:
        return best_task

    if any(p in combined for p in ("task", "kaam", "routine", "काम", "हो गया")):
        return tasks[0]
    return None


def complete_task(
    conn: sqlite3.Connection,
    task_id: int,
    *,
    elderly_id: int,
    actor_name: str,
) -> dict[str, Any]:
    """Mark a pending task as completed and record audit log."""
    row = conn.execute(
        "SELECT id, elderly_id, title, status FROM tasks WHERE id = ?",
        (task_id,),
    ).fetchone()
    if not row or int(row["elderly_id"]) != int(elderly_id):
        return {"ok": False, "error": "Task not found for this elder."}

    _, _, elder_display = _get_primary_caregiver(conn, elderly_id)
    now = _now_iso()
    title = row["title"]

    try:
        conn.execute("BEGIN")
        conn.execute(
            "UPDATE tasks SET status = 'completed', completed_at = ?, updated_at = ? WHERE id = ?",
            (now, now, task_id),
        )
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=ROUTINE_AGENT_NAME,
            action_type="task_completed",
            summary=f"[{elder_display}] {actor_name} completed task: {title}.",
            related_table="tasks",
            related_record_id=task_id,
            metadata={"elder_name": elder_display, "task_title": title, "intent": "task_complete", "requires_approval": 0},
        )
        close_reminder_for_item(conn, "task", task_id, "confirmed")
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "error": f"Database error: {exc}"}

    return {
        "ok": True,
        "task": {"id": task_id, "title": title, "status": "completed"},
        "action_performed": {"type": "task_completed", "label": f"{title} — Completed"},
    }


def _infer_due_iso(text: str) -> str:
    low = (text or "").lower()
    base = datetime.now()
    if any(w in low for w in ("kal", "tomorrow", "कल")):
        base = base + timedelta(days=1)

    hour, minute = 10, 0
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje|बजे)?\b", low)
    if m:
        h = int(m.group(1))
        mn = int(m.group(2) or 0)
        mer = (m.group(3) or "").lower()
        if mer == "pm" and h < 12:
            h += 12
        elif mer == "am" and h == 12:
            h = 0
        elif any(w in low for w in ("shaam", "evening", "raat", "afternoon", "शाम", "रात")) and h < 12:
            h += 12
        if 0 <= h <= 23 and 0 <= mn <= 59:
            hour, minute = h, mn

    return base.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat(timespec="seconds")


def extract_draft_from_text(
    text: str,
    *,
    friendly_name: str,
    caregiver_first: str,
    language_pref: str = "hinglish",
) -> dict[str, Any]:
    """Use Groq to extract a structured task/appointment draft with clean fallback."""
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")
    prompt = f"""You extract daily routine tasks and doctor appointment drafts from elderly care speech.
Current local datetime: {now_iso}.
User: {friendly_name}. Primary caregiver: {caregiver_first}.
Reply language: {language_pref}.

Return ONLY valid JSON with these exact keys:
{{
  "type": "task" | "appointment" | "none",
  "title": "<short clean title>",
  "doctor_name": "<doctor name if appointment else null>",
  "scheduled_time": "<ISO local YYYY-MM-DDTHH:MM:00>",
  "notes": "<concise note>",
  "reply": "<1 short warm sentence telling {friendly_name} it has been sent to {caregiver_first} for approval>"
}}"""

    groq_res = groq_client.generate_reply(prompt, text)
    if groq_res.get("ok"):
        raw = groq_res["content"]
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", raw or "", flags=re.DOTALL)
            parsed = json.loads(m.group(0)) if m else {}
        if isinstance(parsed, dict) and parsed.get("type") in {"task", "appointment"}:
            return parsed

    # Deterministic fallback extraction
    low = (text or "").lower()
    is_appt = any(w in low for w in ("doctor", "dr.", "dr ", "clinic", "hospital", "checkup", "appointment", "डॉक्टर"))
    doc_match = re.search(r"(dr\.?\s+[a-zA-Z]+(?:\s+[a-zA-Z]+)?)", text or "", flags=re.IGNORECASE)
    if doc_match:
        tokens = doc_match.group(1).strip().split()
        stop_words = {"ke", "se", "ko", "ka", "ki", "pe", "par", "at", "on", "in", "for", "with", "today", "tomorrow", "kal", "aaj"}
        while len(tokens) > 2 and tokens[-1].lower() in stop_words:
            tokens.pop()
        doctor_name = " ".join(tokens)
    else:
        doctor_name = "Doctor Visit" if is_appt else None
    due_iso = _infer_due_iso(text)
    reply = {
        "english": f"Sure, {friendly_name}. I saved this draft and sent it to {caregiver_first} for approval.",
        "hindi": f"जी {friendly_name}। मैंने इसे ड्राफ्ट में सेव करके {caregiver_first} को मंजूरी के लिए भेज दिया है।",
        "hinglish": f"Ji {friendly_name}. Maine ise draft save karke {caregiver_first} ko approval ke liye bhej diya hai.",
    }.get(language_pref, f"Saved as a draft for {caregiver_first}'s approval.")

    return {
        "type": "appointment" if is_appt else "task",
        "title": doctor_name if is_appt else text.strip()[:80],
        "doctor_name": doctor_name,
        "scheduled_time": due_iso,
        "notes": text.strip()[:200],
        "reply": reply,
    }


def create_draft_item(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    kind: str,
    title: str,
    raw_text: str,
    scheduled_at: str | None = None,
    doctor_name: str | None = None,
    notes: str | None = None,
    friendly_name: str | None = None,
    language_pref: str = "hinglish",
) -> dict[str, Any]:
    """Extract & save a voice-requested draft with status='draft' and alert caregiver."""
    cg_uid, cg_first, elder_display = _get_primary_caregiver(conn, elderly_id)
    fname = friendly_name or elder_display
    extracted = extract_draft_from_text(
        raw_text, friendly_name=fname, caregiver_first=cg_first, language_pref=language_pref
    )

    final_kind = extracted.get("type") if extracted.get("type") in {"task", "appointment"} else kind
    if final_kind not in {"task", "appointment"}:
        final_kind = "task"

    now = _now_iso()
    due_iso = scheduled_at or extracted.get("scheduled_time") or _infer_due_iso(raw_text)
    if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", str(due_iso)):
        due_iso = _infer_due_iso(raw_text)
    elif len(str(due_iso)) == 16:
        due_iso = f"{due_iso}:00"

    clean_title = (extracted.get("title") or title or raw_text).strip()[:120]
    clean_notes = (notes or extracted.get("notes") or raw_text).strip()[:240]
    clean_doctor = (doctor_name or extracted.get("doctor_name") or clean_title).strip()[:80]

    try:
        conn.execute("BEGIN")
        if final_kind == "appointment":
            cur = conn.execute(
                """
                INSERT INTO appointments (
                    elderly_id, doctor_name, specialty, clinic_name,
                    appointment_at, notes, status, created_at, updated_at
                )
                VALUES (?, ?, 'General Consultation', 'To be confirmed', ?, ?, 'draft', ?, ?)
                """,
                (elderly_id, clean_doctor, due_iso, clean_notes, now, now),
            )
            record_id = int(cur.lastrowid)
            table = "appointments"
            notif_type = "appointment"
            notif_title = f"[{elder_display}] Draft Appointment: {clean_doctor}"
            notif_msg = f"{elder_display} asked to schedule {clean_doctor} ({due_iso[:16].replace('T', ' ')}). Tap Approve or Dismiss."
        else:
            cur = conn.execute(
                """
                INSERT INTO tasks (
                    elderly_id, title, description, category, priority,
                    due_at, status, created_at, updated_at
                )
                VALUES (?, ?, ?, 'routine', 'normal', ?, 'draft', ?, ?)
                """,
                (elderly_id, clean_title, clean_notes, due_iso, now, now),
            )
            record_id = int(cur.lastrowid)
            table = "tasks"
            notif_type = "task"
            notif_title = f"[{elder_display}] Draft Task: {clean_title}"
            notif_msg = f"{elder_display} asked to add \"{clean_title}\" ({due_iso[:16].replace('T', ' ')}). Tap Approve or Dismiss."

        if cg_uid:
            notify_caregiver(
                conn,
                recipient_user_id=cg_uid,
                elderly_id=elderly_id,
                notification_type=notif_type,
                title=notif_title,
                message=notif_msg,
                channel="voice",
                priority="normal",
                related_table=table,
                related_record_id=record_id,
                created_at=now,
            )

        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=ROUTINE_AGENT_NAME,
            action_type="draft_created",
            summary=f"[{elder_display}] Draft {final_kind} saved for {cg_first}'s approval: {clean_doctor if final_kind == 'appointment' else clean_title}.",
            related_table=table,
            related_record_id=record_id,
            metadata={"elder_name": elder_display, "kind": final_kind, "title": clean_title, "intent": "schedule_draft", "requires_approval": 1},
            status="pending",
            created_at=now,
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "error": f"Database error: {exc}"}

    return {
        "ok": True,
        "kind": final_kind,
        "record_id": record_id,
        "primary_caregiver_first": cg_first,
        "reply": extracted.get("reply"),
        "action_performed": {
            "type": "draft_created",
            "label": f"Draft sent to {cg_first} for approval",
        },
    }
