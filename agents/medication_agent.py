"""Medication Adherence Agent — Real SQLite voice-to-DB execution.

Matches natural Hindi, English, and Hinglish mentions against an elder's
approved medications for today, records confirmed/skipped responses, logs
under 'Medication Adherence Agent', and alerts primary caregivers on skips.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from agents.reminder_escalation_agent import close_reminder_for_item

IST = ZoneInfo("Asia/Kolkata")
MED_AGENT_NAME = "Medication Adherence Agent"

_PURPOSE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "blood pressure": ("bp", "blood pressure", "pressure", "beepi", "बीपी", "रक्तचाप"),
    "sugar control": ("sugar", "diabetes", "madhumeh", "शुगर", "मधुमेह"),
    "bone health": ("bone", "calcium", "vitamin", "haddi", "doodh", "कैल्शियम", "हड्डी"),
    "heart care": ("heart", "cholesterol", "dil", "bedtime", "दिल", "कोलेस्ट्रॉल"),
}

_TIME_WINDOW_HINTS: tuple[tuple[tuple[str, ...], tuple[int, int]], ...] = (
    (("subah", "morning", "breakfast", "nashta", "nashte", "सुबह", "नाश्त"), (5, 11)),
    (("dopahar", "lunch", "afternoon", "khane", "दोपहर", "लंच"), (11, 16)),
    (("shaam", "evening", "chai", "tea", "milk", "शाम", "चाय"), (16, 19)),
    (("raat", "night", "sleep", "sone", "bedtime", "dinner", "रात", "सोने"), (19, 24)),
)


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


def find_matching_medicine(
    conn: sqlite3.Connection,
    elderly_id: int,
    text: str,
    *,
    hint_name: str | None = None,
    last_assistant_text: str | None = None,
    prefer_unconfirmed: bool = True,
) -> dict[str, Any] | None:
    """Match an elder's utterance (and optional prior assistant turn) to an approved medication."""
    rows = conn.execute(
        """
        SELECT id, elderly_id, medication_name, dosage, purpose,
               scheduled_time, scheduled_time_label, instructions,
               last_taken_status, last_taken_at
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
        ORDER BY scheduled_time ASC, id ASC
        """,
        (elderly_id,),
    ).fetchall()
    if not rows:
        return None

    meds = [dict(r) for r in rows]
    pool = [m for m in meds if m["last_taken_status"] == "unconfirmed"] if prefer_unconfirmed else meds
    if not pool:
        pool = meds

    combined = f"{hint_name or ''} {text or ''}".lower().strip()

    # 1. Exact / token match on medication name in user utterance or LLM hint (highest priority)
    for m in pool:
        name_low = m["medication_name"].lower()
        base_token = name_low.split()[0]
        if len(base_token) >= 4 and base_token in combined:
            return m
        if hint_name and hint_name.lower() in name_low:
            return m

    # 2. Match on purpose synonyms (e.g. "BP wali", "sugar tablet", "bone health")
    for m in pool:
        purpose_low = (m["purpose"] or "").lower()
        for key, synonyms in _PURPOSE_SYNONYMS.items():
            if key in purpose_low and any(s in combined for s in synonyms):
                return m

    # 3. Match on time-of-day hints (e.g. "subah ki goli", "lunch wali")
    for keywords, (start_h, end_h) in _TIME_WINDOW_HINTS:
        if any(k in combined for k in keywords):
            for m in pool:
                try:
                    hour = int(m["scheduled_time"].split(":")[0])
                except (ValueError, IndexError):
                    continue
                if start_h <= hour < end_h:
                    return m

    # 4. Multi-turn follow-up: if the assistant just named a specific remaining medicine,
    #    match the FIRST unconfirmed medicine mentioned in that last assistant message.
    if last_assistant_text:
        last_low = last_assistant_text.lower()
        mentioned = []
        for m in pool:
            base_token = m["medication_name"].lower().split()[0]
            pos = last_low.find(base_token) if len(base_token) >= 4 else -1
            if pos >= 0:
                mentioned.append((pos, m))
        if mentioned:
            mentioned.sort(key=lambda pair: pair[0])
            return mentioned[0][1]

    # 5. Generic mention ("maine dawai le li") -> most recent/due unconfirmed medicine,
    #    falling back to earliest upcoming unconfirmed medicine.
    now = datetime.now(IST)
    now_min = now.hour * 60 + now.minute
    due_list = []
    for m in pool:
        try:
            h, mn = m["scheduled_time"].split(":")
            med_min = int(h) * 60 + int(mn)
        except (ValueError, IndexError):
            med_min = 0
        if med_min <= now_min + 60:
            due_list.append((med_min, m))

    if due_list:
        due_list.sort(key=lambda pair: pair[0])
        return due_list[0][1]

    return pool[0]


def format_remaining_medicines_reply(
    medicines: list[dict[str, Any]],
    friendly_name: str,
    lang: str,
) -> str:
    """Build a crisp, accurate spoken answer listing today's remaining unconfirmed medicines."""
    remaining = [m for m in medicines if m.get("last_taken_status") == "unconfirmed"]
    if not remaining:
        return {
            "english": f"Great news, {friendly_name}! All of today's medicines are already done.",
            "hindi": f"बहुत अच्छी खबर है {friendly_name}! आज की आपकी सभी दवाइयाँ पूरी हो चुकी हैं।",
            "hinglish": f"Bahut achhi khabar hai {friendly_name}! Aaj ki aapki saari dawaiyaan complete ho chuki hain.",
        }.get(lang, f"All of today's medicines are done, {friendly_name}.")

    count = len(remaining)
    first = remaining[0]
    if lang == "english":
        if count == 1:
            return (
                f"{friendly_name}, only 1 medicine is left today: {first['medication_name']} at "
                f"{first['scheduled_time_label']}. Just tell me once you take it."
            )
        names = ", ".join(f"{m['medication_name']} at {m['scheduled_time_label']}" for m in remaining[:3])
        more = f" and {count - 3} more" if count > 3 else ""
        return f"{friendly_name}, you have {count} medicines left today: {names}{more}. Let me know once you take one."

    if lang == "hindi":
        if count == 1:
            return (
                f"{friendly_name}, आज बस 1 दवाई बाकी है: {first['medication_name']}, "
                f"{first['scheduled_time_label']} बजे। ले लेने के बाद मुझे बता दीजिएगा।"
            )
        names = ", ".join(f"{m['medication_name']} ({m['scheduled_time_label']})" for m in remaining[:3])
        more = f" और {count - 3} अन्य" if count > 3 else ""
        return f"{friendly_name}, आज आपकी {count} दवाइयाँ बाकी हैं: {names}{more}। लेने के बाद मुझे बता दीजिएगा।"

    # Hinglish
    if count == 1:
        return (
            f"{friendly_name}, aaj bas 1 dawai baaki hai: {first['medication_name']} "
            f"{first['scheduled_time_label']} par. Le lene ke baad bata dijiyega."
        )
    names = ", ".join(f"{m['medication_name']} ({m['scheduled_time_label']})" for m in remaining[:3])
    more = f" aur {count - 3} aur" if count > 3 else ""
    return f"{friendly_name}, aaj aapki {count} dawaiyaan baaki hain: {names}{more}. Jo le lein, mujhe bata dijiyega."


def record_response(
    conn: sqlite3.Connection,
    med_id: int,
    status: str,
    *,
    elderly_id: int,
    actor_name: str,
    note: str | None = None,
    source: str = "voice",
) -> dict[str, Any]:
    """Update a medication response in SQLite, log audit event, and notify on skip."""
    if status not in {"confirmed", "skipped", "unconfirmed"}:
        return {"ok": False, "error": f"Invalid status '{status}'."}

    med_row = conn.execute(
        """
        SELECT id, elderly_id, medication_name, scheduled_time, scheduled_time_label,
               last_taken_status, approval_status
        FROM medication_schedules
        WHERE id = ? AND is_active = 1
        """,
        (med_id,),
    ).fetchone()
    if med_row is None:
        return {"ok": False, "error": "Medicine not found."}
    if int(med_row["elderly_id"]) != int(elderly_id):
        return {"ok": False, "error": "Medicine does not belong to this elder."}
    if med_row["approval_status"] != "approved":
        return {"ok": False, "error": "Medicine is awaiting caregiver approval."}

    cg_uid, cg_first, elder_display = _get_primary_caregiver(conn, elderly_id)
    now = _now_iso()
    taken_at = None if status == "unconfirmed" else now
    med_name = med_row["medication_name"]
    time_label = med_row["scheduled_time_label"]

    action_type = {
        "confirmed": "dose_confirmed",
        "skipped": "dose_skipped",
        "unconfirmed": "dose_reset",
    }[status]
    verb = {
        "confirmed": "confirmed",
        "skipped": "skipped",
        "unconfirmed": "reset to pending",
    }[status]
    summary = f"[{elder_display}] {actor_name} {verb} {med_name} ({time_label}) via {source}."
    if note:
        summary += f" Note: {note}"

    notif_sent = False
    try:
        conn.execute("BEGIN")
        conn.execute(
            """
            UPDATE medication_schedules
            SET last_taken_status = ?, last_taken_at = ?, last_note = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, taken_at, note, now, med_id),
        )
        conn.execute(
            """
            INSERT INTO agent_activity_logs (
                elderly_id, agent_name, action_type, summary,
                related_table, related_record_id, metadata_json, status, created_at
            )
            VALUES (?, ?, ?, ?, 'medication_schedules', ?, ?, ?, ?)
            """,
            (
                elderly_id,
                MED_AGENT_NAME,
                action_type,
                summary,
                med_id,
                json.dumps(
                    {
                        "elder_name": elder_display,
                        "medication_name": med_name,
                        "scheduled_time": med_row["scheduled_time"],
                        "previous_status": med_row["last_taken_status"],
                        "new_status": status,
                        "source": source,
                        "requires_approval": 0,
                    }
                ),
                "escalated" if status == "skipped" else "completed",
                now,
            ),
        )
        if status == "skipped" and cg_uid:
            conn.execute(
                """
                INSERT INTO notifications (
                    recipient_user_id, elderly_id, notification_type, title,
                    message, channel, priority, is_read, status,
                    related_table, related_record_id, created_at
                )
                VALUES (?, ?, 'medication_skipped', ?, ?, 'voice', 'high', 0, 'sent', 'medication_schedules', ?, ?)
                """,
                (
                    cg_uid,
                    elderly_id,
                    f"[{elder_display}] Skipped {med_name}",
                    f"{elder_display} skipped {med_name} ({time_label}) via voice assistant.",
                    med_id,
                    now,
                ),
            )
            notif_sent = True
        if status in {"confirmed", "skipped"}:
            close_reminder_for_item(conn, "medicine", med_id, status)
        stock_info: dict[str, Any] | None = None
        if status == "confirmed" and med_row["last_taken_status"] != "confirmed":
            try:
                from routes.pill_refill import decrement_stock_on_taken  # noqa: PLC0415

                stock_info = decrement_stock_on_taken(conn, med_id, elderly_id)
            except Exception:
                stock_info = None
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "error": f"Database error: {exc}"}

    label_suffix = {"confirmed": "Taken", "skipped": "Skipped", "unconfirmed": "Pending"}[status]
    return {
        "ok": True,
        "medicine": dict(med_row) | {"last_taken_status": status, "last_taken_at": taken_at},
        "notification_sent": notif_sent,
        "primary_caregiver_first": cg_first,
        "action_performed": {
            "type": f"medicine_{status}",
            "label": f"{med_name} — {label_suffix}",
        },
    }
