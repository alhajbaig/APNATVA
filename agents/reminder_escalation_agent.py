"""Agent 4 (DETERMINISTIC — ZERO LLM) — Reminder Escalation Agent (Phase 5).

Strictly deterministic Python timing & escalation rules with explicit IST
timezone handling (Asia/Kolkata). NEVER imports Groq or any LLM module.

3-Stage Escalation Ladder:
1. due_1 (0 min overdue)               -> Elder popup + chime + TTS (no caregiver alert).
2. due_2 (nudge_delay_mins or snooze)  -> Firmer elder reminder (max 2 snoozes).
3. escalated_caregiver (escalate_delay_mins OR past 2nd snooze)
                                       -> status='missed', caregiver notification,
                                          persistent caregiver escalation banner,
                                          audit log (requires_approval: 1).
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from services.audit_logger import log_agent_action
from services.auth_helpers import caregiver_owns_elder, derive_friendly_name
from services.notifier import notify_caregiver

IST = ZoneInfo("Asia/Kolkata")
REMINDER_AGENT_NAME = "Reminder Escalation Agent"

DEFAULT_LOOKBACK_MINS = 60
DEFAULT_NUDGE_MINS = 5
DEFAULT_ESCALATE_MINS = 10
MAX_SNOOZES = 2

MIN_NUDGE_MINS = 1
MAX_NUDGE_MINS = 30
MIN_ESCALATE_MINS = 2
MAX_ESCALATE_MINS = 60

_TIME_24H_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_TIME_12H_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*(AM|PM)$", re.IGNORECASE)
_ISO_DT_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{1,2}):(\d{2})")


def now_ist_dt(now_ist: datetime | None = None) -> datetime:
    """Return timezone-aware current IST datetime."""
    if now_ist is None:
        return datetime.now(IST)
    if now_ist.tzinfo is None:
        return now_ist.replace(tzinfo=IST)
    return now_ist.astimezone(IST)


def format_time_label(raw_time: str) -> str:
    """Return clean 12-hour label like '08:00 AM'."""
    dt = parse_today_time_ist(raw_time)
    if dt is not None:
        return dt.strftime("%I:%M %p")
    return str(raw_time or "").strip()


def parse_today_time_ist(raw_time: str | None, base_dt: datetime | None = None) -> datetime | None:
    """Parse HH:MM (24h), HH:MM AM/PM (12h), or ISO datetime into an IST datetime.

    For ISO datetimes (used by tasks), preserves the original date so future/past
    dated tasks do NOT trigger on the wrong day.
    """
    ref = now_ist_dt(base_dt)
    text = str(raw_time or "").strip()
    if not text:
        return None

    m_iso = _ISO_DT_RE.match(text)
    if m_iso:
        year, month, day, hour, minute = map(int, m_iso.groups())
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            try:
                return datetime(year, month, day, hour, minute, 0, tzinfo=IST)
            except ValueError:
                return None
        return None

    m_12 = _TIME_12H_RE.match(text)
    if m_12:
        hour = int(m_12.group(1))
        minute = int(m_12.group(2))
        mer = m_12.group(3).upper()
        if not (1 <= hour <= 12 and 0 <= minute <= 59):
            return None
        if mer == "PM" and hour != 12:
            hour += 12
        elif mer == "AM" and hour == 12:
            hour = 0
        return ref.replace(hour=hour, minute=minute, second=0, microsecond=0)

    m_24 = _TIME_24H_RE.match(text)
    if m_24:
        hour = int(m_24.group(1))
        minute = int(m_24.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return ref.replace(hour=hour, minute=minute, second=0, microsecond=0)

    return None


def _parse_iso_ist(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=IST)
        return dt.astimezone(IST)
    except ValueError:
        return None


def _clamp_intervals(nudge: Any, escalate: Any) -> tuple[int, int]:
    try:
        n = int(nudge) if nudge is not None else DEFAULT_NUDGE_MINS
    except (TypeError, ValueError):
        n = DEFAULT_NUDGE_MINS
    try:
        e = int(escalate) if escalate is not None else DEFAULT_ESCALATE_MINS
    except (TypeError, ValueError):
        e = DEFAULT_ESCALATE_MINS
    n = max(MIN_NUDGE_MINS, min(MAX_NUDGE_MINS, n))
    e = max(MIN_ESCALATE_MINS, min(MAX_ESCALATE_MINS, e))
    if e <= n:
        e = min(MAX_ESCALATE_MINS, n + 1)
    return n, e


def validate_reminder_intervals(nudge_raw: Any, escalate_raw: Any) -> tuple[int | None, int | None, str | None]:
    """Validate caregiver-configured per-elder reminder intervals."""
    try:
        nudge = int(str(nudge_raw).strip())
    except (TypeError, ValueError):
        return None, None, "First nudge delay must be a whole number of minutes."
    try:
        escalate = int(str(escalate_raw).strip())
    except (TypeError, ValueError):
        return None, None, "Escalation delay must be a whole number of minutes."

    if not (MIN_NUDGE_MINS <= nudge <= MAX_NUDGE_MINS):
        return None, None, f"Nudge delay must be between {MIN_NUDGE_MINS} and {MAX_NUDGE_MINS} minutes."
    if not (MIN_ESCALATE_MINS <= escalate <= MAX_ESCALATE_MINS):
        return None, None, f"Escalation delay must be between {MIN_ESCALATE_MINS} and {MAX_ESCALATE_MINS} minutes."
    if escalate <= nudge:
        return None, None, "Escalation delay must be greater than the nudge delay."
    return nudge, escalate, None


def _get_primary_caregiver_uid(conn: sqlite3.Connection, elderly_id: int) -> int | None:
    row = conn.execute(
        """
        SELECT COALESCE(c.user_id, ep.primary_caregiver_id) AS cg_uid
        FROM elderly_profiles ep
        LEFT JOIN caregivers c ON c.elderly_id = ep.id AND c.is_primary = 1
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    if row and row["cg_uid"]:
        return int(row["cg_uid"])
    return None


def _build_spoken_prompt(
    *,
    friendly_name: str,
    item_type: str,
    item_title: str,
    item_meta: str | None,
    stage: str,
    language_pref: str,
) -> tuple[str, str]:
    lang = (language_pref or "hinglish").lower()
    meta_str = f" {item_meta.strip()}" if item_meta else ""
    is_med = item_type == "medicine"

    if lang == "hindi":
        if is_med:
            if stage == "due_2":
                return f"{friendly_name}, {item_title}{meta_str} अभी भी बाकी है। कृपया अभी ले लीजिए।", "hi-IN"
            return f"{friendly_name}, आपकी {item_title}{meta_str} का समय हो गया है। क्या आपने ले ली?", "hi-IN"
        if stage == "due_2":
            return f"{friendly_name}, {item_title} अभी भी बाकी है। कृपया इसे पूरा कर लीजिए।", "hi-IN"
        return f"{friendly_name}, {item_title} का समय हो गया है। क्या यह पूरा हो गया?", "hi-IN"

    if lang == "english":
        if is_med:
            if stage == "due_2":
                return f"{friendly_name}, your {item_title}{meta_str} is still due. Please take it now.", "en-IN"
            return f"{friendly_name}, it is time for your {item_title}{meta_str}. Have you taken it?", "en-IN"
        if stage == "due_2":
            return f"{friendly_name}, {item_title} is still pending. Please take care of it now.", "en-IN"
        return f"{friendly_name}, it is time for {item_title}. Have you completed it?", "en-IN"

    # Hinglish (default)
    if is_med:
        if stage == "due_2":
            return f"{friendly_name}, {item_title}{meta_str} abhi bhi baki hai. Please abhi le lijiye.", "hi-IN"
        return f"{friendly_name}, aapki {item_title}{meta_str} ka samay ho gaya hai. Kya aapne le li?", "hi-IN"
    if stage == "due_2":
        return f"{friendly_name}, {item_title} abhi bhi baki hai. Please abhi complete kar lijiye.", "hi-IN"
    return f"{friendly_name}, {item_title} ka samay ho gaya hai. Kya yeh ho gaya?", "hi-IN"


def _escalate_row(
    conn: sqlite3.Connection,
    *,
    reminder_id: int,
    elderly_id: int,
    elder_display: str,
    item_type: str,
    item_id: int,
    item_title: str,
    item_meta: str | None,
    scheduled_time: str,
    overdue_mins: float,
    now_iso: str,
) -> bool:
    """Atomically transition a reminder into Stage 3 (escalated_caregiver / missed)."""
    cur = conn.execute(
        """
        UPDATE reminder_events
        SET stage = 'escalated_caregiver',
            status = 'missed',
            snooze_until = NULL,
            escalated_at = COALESCE(escalated_at, ?),
            last_notified_at = ?
        WHERE id = ? AND status IN ('active', 'snoozed')
        """,
        (now_iso, now_iso, reminder_id),
    )
    if cur.rowcount == 0:
        return False

    time_label = format_time_label(scheduled_time)
    meta_part = f" ({item_meta})" if item_meta else ""
    unanswered_mins = max(1, int(round(overdue_mins)))
    message = (
        f"{elder_display} missed {item_title}{meta_part} — scheduled at {time_label}, "
        f"unanswered for {unanswered_mins} min."
    )
    title = f"[{elder_display}] Missed {'Medicine' if item_type == 'medicine' else 'Task'}: {item_title}"

    cg_uid = _get_primary_caregiver_uid(conn, elderly_id)
    if cg_uid:
        notify_caregiver(
            conn,
            recipient_user_id=cg_uid,
            elderly_id=elderly_id,
            notification_type="medication_reminder" if item_type == "medicine" else "task",
            title=title,
            message=message,
            channel="in_app",
            priority="urgent",
            related_table="reminder_events",
            related_record_id=reminder_id,
            created_at=now_iso,
        )

    log_agent_action(
        conn,
        elderly_id=elderly_id,
        agent_name=REMINDER_AGENT_NAME,
        action_type="missed_dose_escalated",
        summary=f"[{elder_display}] Escalated missed {item_type}: {item_title}{meta_part} ({time_label}, {unanswered_mins} min overdue).",
        related_table="reminder_events",
        related_record_id=reminder_id,
        metadata={
            "elder_name": elder_display,
            "item_type": item_type,
            "item_id": item_id,
            "item_title": item_title,
            "scheduled_time": scheduled_time,
            "overdue_mins": unanswered_mins,
            "requires_approval": 1,
        },
        status="escalated",
        created_at=now_iso,
    )
    return True


def close_reminder_for_item(
    conn: sqlite3.Connection,
    item_type: str,
    item_id: int,
    new_status: str = "confirmed",
    *,
    due_date: str | None = None,
    now_ist: datetime | None = None,
) -> int:
    """Close any open (active/snoozed/missed) reminder row for an item (cross-channel sync).

    Safe to call inside an existing SQLite transaction; does NOT call commit().
    """
    if item_type not in {"medicine", "task"}:
        return 0
    if new_status not in {"confirmed", "skipped", "resolved_by_caregiver"}:
        return 0

    now_dt = now_ist_dt(now_ist)
    target_date = due_date or now_dt.date().isoformat()
    now_iso = now_dt.isoformat(timespec="seconds")

    rows = conn.execute(
        """
        SELECT id FROM reminder_events
        WHERE item_type = ? AND item_id = ? AND due_date = ?
          AND status IN ('active', 'snoozed', 'missed')
        """,
        (item_type, int(item_id), target_date),
    ).fetchall()
    if not rows:
        return 0

    ids = [int(r["id"]) for r in rows]
    placeholders = ",".join("?" for _ in ids)
    conn.execute(
        f"UPDATE reminder_events SET status = ?, snooze_until = NULL, last_notified_at = ? WHERE id IN ({placeholders})",
        (new_status, now_iso, *ids),
    )
    if new_status in {"confirmed", "resolved_by_caregiver"}:
        conn.execute(
            f"""
            UPDATE notifications
            SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?)
            WHERE related_table = 'reminder_events' AND related_record_id IN ({placeholders}) AND is_read = 0
            """,
            (now_iso, *ids),
        )
    return len(ids)


def evaluate_due_reminders(
    conn: sqlite3.Connection,
    now_ist: datetime | None = None,
    *,
    lookback_mins: int = DEFAULT_LOOKBACK_MINS,
) -> dict[str, int]:
    """Deterministically evaluate approved medicines and pending tasks for today (IST)."""
    now = now_ist_dt(now_ist)
    due_date = now.date().isoformat()
    now_iso = now.isoformat(timespec="seconds")

    stats = {"created_due_1": 0, "advanced_due_2": 0, "escalated": 0, "synced_closed": 0}

    # Defensive cross-channel sync: close open reminders if underlying item already handled
    open_rems = conn.execute(
        """
        SELECT id, item_type, item_id FROM reminder_events
        WHERE due_date = ? AND status IN ('active', 'snoozed', 'missed')
        """,
        (due_date,),
    ).fetchall()
    for r in open_rems:
        if r["item_type"] == "medicine":
            m = conn.execute(
                "SELECT last_taken_status, approval_status, is_active FROM medication_schedules WHERE id = ?",
                (int(r["item_id"]),),
            ).fetchone()
            if m is None or not m["is_active"] or m["approval_status"] != "approved":
                stats["synced_closed"] += close_reminder_for_item(conn, "medicine", int(r["item_id"]), "resolved_by_caregiver", due_date=due_date, now_ist=now)
            elif m["last_taken_status"] == "confirmed":
                stats["synced_closed"] += close_reminder_for_item(conn, "medicine", int(r["item_id"]), "confirmed", due_date=due_date, now_ist=now)
            elif m["last_taken_status"] == "skipped":
                stats["synced_closed"] += close_reminder_for_item(conn, "medicine", int(r["item_id"]), "skipped", due_date=due_date, now_ist=now)
        elif r["item_type"] == "task":
            t = conn.execute("SELECT status FROM tasks WHERE id = ?", (int(r["item_id"]),)).fetchone()
            if t is None or t["status"] == "cancelled":
                stats["synced_closed"] += close_reminder_for_item(conn, "task", int(r["item_id"]), "skipped", due_date=due_date, now_ist=now)
            elif t["status"] == "completed":
                stats["synced_closed"] += close_reminder_for_item(conn, "task", int(r["item_id"]), "confirmed", due_date=due_date, now_ist=now)

    candidates: list[dict[str, Any]] = []

    med_rows = conn.execute(
        """
        SELECT
            m.id, m.elderly_id, m.medication_name, m.dosage, m.scheduled_time,
            m.instructions, ep.display_name, ep.nudge_delay_mins, ep.escalate_delay_mins
        FROM medication_schedules m
        JOIN elderly_profiles ep ON ep.id = m.elderly_id
        WHERE m.is_active = 1
          AND m.approval_status = 'approved'
          AND m.last_taken_status = 'unconfirmed'
        """
    ).fetchall()
    for m in med_rows:
        due_dt = parse_today_time_ist(m["scheduled_time"], now)
        if due_dt is None:
            continue
        candidates.append(
            {
                "item_type": "medicine",
                "item_id": int(m["id"]),
                "elderly_id": int(m["elderly_id"]),
                "elder_display": m["display_name"] or "Elder",
                "item_title": m["medication_name"],
                "item_meta": m["dosage"] or "",
                "scheduled_time": m["scheduled_time"],
                "due_dt": due_dt,
                "nudge_mins": m["nudge_delay_mins"],
                "escalate_mins": m["escalate_delay_mins"],
            }
        )

    task_rows = conn.execute(
        """
        SELECT
            t.id, t.elderly_id, t.title, t.description, t.due_at,
            ep.display_name, ep.nudge_delay_mins, ep.escalate_delay_mins
        FROM tasks t
        JOIN elderly_profiles ep ON ep.id = t.elderly_id
        WHERE t.status IN ('pending', 'in_progress')
          AND t.due_at IS NOT NULL AND t.due_at != ''
        """
    ).fetchall()
    for t in task_rows:
        due_dt = parse_today_time_ist(t["due_at"], now)
        if due_dt is None or due_dt.date() != now.date():
            continue
        candidates.append(
            {
                "item_type": "task",
                "item_id": int(t["id"]),
                "elderly_id": int(t["elderly_id"]),
                "elder_display": t["display_name"] or "Elder",
                "item_title": t["title"],
                "item_meta": (t["description"] or "")[:120],
                "scheduled_time": due_dt.strftime("%H:%M"),
                "due_dt": due_dt,
                "nudge_mins": t["nudge_delay_mins"],
                "escalate_mins": t["escalate_delay_mins"],
            }
        )

    for c in candidates:
        overdue_mins = (now - c["due_dt"]).total_seconds() / 60.0
        if overdue_mins < 0:
            continue

        nudge_mins, escalate_mins = _clamp_intervals(c["nudge_mins"], c["escalate_mins"])
        existing = conn.execute(
            """
            SELECT * FROM reminder_events
            WHERE item_type = ? AND item_id = ? AND due_date = ?
            LIMIT 1
            """,
            (c["item_type"], c["item_id"], due_date),
        ).fetchone()

        if existing is None:
            if overdue_mins > lookback_mins:
                continue
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO reminder_events (
                    elderly_id, item_type, item_id, item_title, item_meta,
                    due_date, scheduled_time, stage, status, snooze_count,
                    snooze_until, last_notified_at, escalated_at, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'due_1', 'active', 0, NULL, ?, NULL, ?)
                """,
                (
                    c["elderly_id"], c["item_type"], c["item_id"], c["item_title"],
                    c["item_meta"], due_date, c["scheduled_time"], now_iso, now_iso,
                ),
            )
            if cur.rowcount > 0:
                stats["created_due_1"] += 1
            continue

        status = existing["status"]
        stage = existing["stage"]
        snooze_count = int(existing["snooze_count"] or 0)
        rem_id = int(existing["id"])

        if status in {"confirmed", "skipped", "missed", "resolved_by_caregiver"}:
            continue

        if status == "snoozed":
            snooze_until = _parse_iso_ist(existing["snooze_until"])
            if snooze_until is None or now >= snooze_until:
                if snooze_count >= MAX_SNOOZES:
                    if _escalate_row(
                        conn,
                        reminder_id=rem_id,
                        elderly_id=c["elderly_id"],
                        elder_display=c["elder_display"],
                        item_type=c["item_type"],
                        item_id=c["item_id"],
                        item_title=c["item_title"],
                        item_meta=c["item_meta"],
                        scheduled_time=c["scheduled_time"],
                        overdue_mins=overdue_mins,
                        now_iso=now_iso,
                    ):
                        stats["escalated"] += 1
                else:
                    conn.execute(
                        """
                        UPDATE reminder_events
                        SET stage = 'due_2', status = 'active', snooze_until = NULL, last_notified_at = ?
                        WHERE id = ?
                        """,
                        (now_iso, rem_id),
                    )
                    stats["advanced_due_2"] += 1
            continue

        # status == 'active'
        if stage == "due_1":
            if overdue_mins >= escalate_mins:
                if _escalate_row(
                    conn,
                    reminder_id=rem_id,
                    elderly_id=c["elderly_id"],
                    elder_display=c["elder_display"],
                    item_type=c["item_type"],
                    item_id=c["item_id"],
                    item_title=c["item_title"],
                    item_meta=c["item_meta"],
                    scheduled_time=c["scheduled_time"],
                    overdue_mins=overdue_mins,
                    now_iso=now_iso,
                ):
                    stats["escalated"] += 1
            elif overdue_mins >= nudge_mins:
                conn.execute(
                    "UPDATE reminder_events SET stage = 'due_2', last_notified_at = ? WHERE id = ?",
                    (now_iso, rem_id),
                )
                stats["advanced_due_2"] += 1
        elif stage == "due_2":
            last_dt = _parse_iso_ist(existing["last_notified_at"]) or c["due_dt"]
            since_last_mins = (now - last_dt).total_seconds() / 60.0
            should_escalate = (
                (snooze_count >= MAX_SNOOZES and since_last_mins >= nudge_mins)
                or overdue_mins >= escalate_mins
            )
            if should_escalate:
                if _escalate_row(
                    conn,
                    reminder_id=rem_id,
                    elderly_id=c["elderly_id"],
                    elder_display=c["elder_display"],
                    item_type=c["item_type"],
                    item_id=c["item_id"],
                    item_title=c["item_title"],
                    item_meta=c["item_meta"],
                    scheduled_time=c["scheduled_time"],
                    overdue_mins=overdue_mins,
                    now_iso=now_iso,
                ):
                    stats["escalated"] += 1

    conn.commit()
    return stats


def get_active_reminders_for_elder(
    conn: sqlite3.Connection, elderly_id: int, now_ist: datetime | None = None
) -> dict[str, Any]:
    """Return active Stage 1/2 reminders for the logged-in elder + SOS suppression flag."""
    now = now_ist_dt(now_ist)
    due_date = now.date().isoformat()

    # Check if Phase 4 SOS is active/acknowledged for this elder (SOS ALWAYS WINS!)
    sos_row = conn.execute(
        """
        SELECT id, status FROM emergency_alerts
        WHERE elderly_id = ? AND status IN ('active', 'acknowledged')
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    emergency_active = sos_row is not None

    ep = conn.execute(
        """
        SELECT ep.display_name, COALESCE(ep.nudge_delay_mins, 5) AS nudge_delay_mins,
               COALESCE(ep.escalate_delay_mins, 10) AS escalate_delay_mins,
               u.full_name, u.language_pref
        FROM elderly_profiles ep
        JOIN users u ON u.id = ep.user_id
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    if ep is None:
        return {"reminders": [], "emergency_active": emergency_active, "nudge_delay_mins": 5, "max_snoozes": MAX_SNOOZES}

    nudge_mins, escalate_mins = _clamp_intervals(ep["nudge_delay_mins"], ep["escalate_delay_mins"])
    lang = ep["language_pref"] or "hinglish"
    friendly = derive_friendly_name(ep["full_name"] or ep["display_name"], lang)

    rows = conn.execute(
        """
        SELECT id, elderly_id, item_type, item_id, item_title, item_meta,
               due_date, scheduled_time, stage, status, snooze_count,
               snooze_until, last_notified_at, escalated_at
        FROM reminder_events
        WHERE elderly_id = ? AND due_date = ? AND status = 'active'
        ORDER BY CASE WHEN stage = 'due_2' THEN 0 ELSE 1 END, scheduled_time ASC, id ASC
        """,
        (elderly_id, due_date),
    ).fetchall()

    reminders: list[dict[str, Any]] = []
    for r in rows:
        spoken, locale = _build_spoken_prompt(
            friendly_name=friendly,
            item_type=r["item_type"],
            item_title=r["item_title"],
            item_meta=r["item_meta"],
            stage=r["stage"],
            language_pref=lang,
        )
        snooze_count = int(r["snooze_count"] or 0)
        reminders.append(
            {
                "id": int(r["id"]),
                "elderly_id": int(r["elderly_id"]),
                "item_type": r["item_type"],
                "item_id": int(r["item_id"]),
                "item_title": r["item_title"],
                "item_meta": r["item_meta"] or "",
                "due_date": r["due_date"],
                "scheduled_time": r["scheduled_time"],
                "scheduled_time_label": format_time_label(r["scheduled_time"]),
                "stage": r["stage"],
                "status": r["status"],
                "snooze_count": snooze_count,
                "can_snooze": snooze_count < MAX_SNOOZES,
                "snoozes_remaining": max(0, MAX_SNOOZES - snooze_count),
                "nudge_delay_mins": nudge_mins,
                "escalate_delay_mins": escalate_mins,
                "last_notified_at": r["last_notified_at"],
                "spoken_prompt": spoken,
                "prompt_locale": locale,
            }
        )

    return {
        "reminders": reminders,
        "emergency_active": emergency_active,
        "nudge_delay_mins": nudge_mins,
        "escalate_delay_mins": escalate_mins,
        "max_snoozes": MAX_SNOOZES,
    }


def respond_to_reminder(
    conn: sqlite3.Connection,
    reminder_id: int,
    elderly_id: int,
    action: str,
    *,
    actor_name: str = "Elder",
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    """Handle elder action on a reminder: 'confirm' | 'snooze' | 'skip'."""
    act = str(action or "").strip().lower()
    if act not in {"confirm", "snooze", "skip"}:
        return {"ok": False, "status_code": 400, "error": "Action must be confirm, snooze, or skip."}

    row = conn.execute(
        """
        SELECT r.*, ep.display_name, ep.nudge_delay_mins, ep.escalate_delay_mins
        FROM reminder_events r
        JOIN elderly_profiles ep ON ep.id = r.elderly_id
        WHERE r.id = ?
        LIMIT 1
        """,
        (reminder_id,),
    ).fetchone()
    if row is None:
        return {"ok": False, "status_code": 404, "error": "Reminder not found."}
    if int(row["elderly_id"]) != int(elderly_id):
        return {"ok": False, "status_code": 403, "error": "Forbidden: reminder belongs to another elder."}

    now = now_ist_dt(now_ist)
    now_iso = now.isoformat(timespec="seconds")
    nudge_mins, _ = _clamp_intervals(row["nudge_delay_mins"], row["escalate_delay_mins"])
    elder_display = row["display_name"] or "Elder"
    item_type = row["item_type"]
    item_id = int(row["item_id"])
    item_title = row["item_title"]
    item_meta = row["item_meta"] or ""
    sched_time = row["scheduled_time"]
    snooze_count = int(row["snooze_count"] or 0)

    try:
        conn.execute("BEGIN")
        if act == "confirm":
            if item_type == "medicine":
                conn.execute(
                    """
                    UPDATE medication_schedules
                    SET last_taken_status = 'confirmed', last_taken_at = ?, updated_at = ?
                    WHERE id = ? AND elderly_id = ?
                    """,
                    (now_iso, now_iso, item_id, elderly_id),
                )
            else:
                conn.execute(
                    "UPDATE tasks SET status = 'completed', completed_at = ?, updated_at = ? WHERE id = ? AND elderly_id = ?",
                    (now_iso, now_iso, item_id, elderly_id),
                )
            conn.execute(
                "UPDATE reminder_events SET status = 'confirmed', snooze_until = NULL, last_notified_at = ? WHERE id = ?",
                (now_iso, reminder_id),
            )
            conn.execute(
                """
                UPDATE notifications
                SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?)
                WHERE related_table = 'reminder_events' AND related_record_id = ? AND is_read = 0
                """,
                (now_iso, reminder_id),
            )
            log_agent_action(
                conn,
                elderly_id=elderly_id,
                agent_name=REMINDER_AGENT_NAME,
                action_type="reminder_confirmed",
                summary=f"[{elder_display}] {actor_name} confirmed {item_title} from proactive reminder.",
                related_table="reminder_events",
                related_record_id=reminder_id,
                metadata={"elder_name": elder_display, "item_type": item_type, "item_id": item_id, "requires_approval": 0},
                created_at=now_iso,
            )
            conn.commit()
            return {"ok": True, "status": "confirmed", "escalated": False, "message": f"{item_title} marked taken."}

        if act == "skip":
            cg_uid = _get_primary_caregiver_uid(conn, elderly_id)
            if item_type == "medicine":
                conn.execute(
                    """
                    UPDATE medication_schedules
                    SET last_taken_status = 'skipped', last_taken_at = ?, updated_at = ?
                    WHERE id = ? AND elderly_id = ?
                    """,
                    (now_iso, now_iso, item_id, elderly_id),
                )
            else:
                conn.execute(
                    "UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ? AND elderly_id = ?",
                    (now_iso, item_id, elderly_id),
                )
            conn.execute(
                "UPDATE reminder_events SET status = 'skipped', snooze_until = NULL, last_notified_at = ? WHERE id = ?",
                (now_iso, reminder_id),
            )
            if cg_uid:
                notify_caregiver(
                    conn,
                    recipient_user_id=cg_uid,
                    elderly_id=elderly_id,
                    notification_type="medication_skipped" if item_type == "medicine" else "task",
                    title=f"[{elder_display}] Skipped {item_title}",
                    message=f"{elder_display} skipped {item_title} ({format_time_label(sched_time)}) from reminder popup.",
                    channel="in_app",
                    priority="high",
                    related_table="reminder_events",
                    related_record_id=reminder_id,
                    created_at=now_iso,
                )
            log_agent_action(
                conn,
                elderly_id=elderly_id,
                agent_name=REMINDER_AGENT_NAME,
                action_type="reminder_skipped",
                summary=f"[{elder_display}] {actor_name} skipped {item_title} from proactive reminder.",
                related_table="reminder_events",
                related_record_id=reminder_id,
                metadata={"elder_name": elder_display, "item_type": item_type, "item_id": item_id, "requires_approval": 0},
                status="escalated",
                created_at=now_iso,
            )
            conn.commit()
            return {"ok": True, "status": "skipped", "escalated": False, "message": f"{item_title} skipped. Caregiver notified."}

        # act == "snooze"
        if snooze_count >= MAX_SNOOZES:
            due_dt = parse_today_time_ist(sched_time, now) or now
            overdue_mins = max(1.0, (now - due_dt).total_seconds() / 60.0)
            _escalate_row(
                conn,
                reminder_id=reminder_id,
                elderly_id=elderly_id,
                elder_display=elder_display,
                item_type=item_type,
                item_id=item_id,
                item_title=item_title,
                item_meta=item_meta,
                scheduled_time=sched_time,
                overdue_mins=overdue_mins,
                now_iso=now_iso,
            )
            conn.commit()
            return {
                "ok": True,
                "status": "missed",
                "stage": "escalated_caregiver",
                "escalated": True,
                "snooze_count": snooze_count,
                "message": "Maximum snoozes reached — your caregiver has been notified gently.",
            }

        new_count = snooze_count + 1
        snooze_until_dt = now + timedelta(minutes=nudge_mins)
        snooze_until_iso = snooze_until_dt.isoformat(timespec="seconds")
        conn.execute(
            """
            UPDATE reminder_events
            SET status = 'snoozed', snooze_count = ?, snooze_until = ?, last_notified_at = ?
            WHERE id = ?
            """,
            (new_count, snooze_until_iso, now_iso, reminder_id),
        )
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=REMINDER_AGENT_NAME,
            action_type="reminder_snoozed",
            summary=f"[{elder_display}] Snoozed {item_title} for {nudge_mins} min ({new_count}/{MAX_SNOOZES}).",
            related_table="reminder_events",
            related_record_id=reminder_id,
            metadata={"elder_name": elder_display, "snooze_count": new_count, "snooze_until": snooze_until_iso, "requires_approval": 0},
            created_at=now_iso,
        )
        conn.commit()
        return {
            "ok": True,
            "status": "snoozed",
            "escalated": False,
            "snooze_count": new_count,
            "snooze_until": snooze_until_iso,
            "nudge_delay_mins": nudge_mins,
            "message": f"Okay, I will remind you again in {nudge_mins} min.",
        }
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "status_code": 500, "error": f"Database error: {exc}"}


def get_caregiver_escalations(conn: sqlite3.Connection, caregiver_user_id: int) -> list[dict[str, Any]]:
    """Return active missed-dose / task escalations across ALL linked elders (max 3)."""
    rows = conn.execute(
        """
        SELECT
            r.id, r.elderly_id, r.item_type, r.item_id, r.item_title, r.item_meta,
            r.due_date, r.scheduled_time, r.stage, r.status, r.snooze_count,
            r.escalated_at, r.last_notified_at,
            ep.display_name AS elder_display_name,
            ep.emergency_contact_phone,
            u.full_name AS elder_name,
            u.login_code AS elder_login_code,
            u.phone AS elder_phone
        FROM reminder_events r
        JOIN elderly_profiles ep ON ep.id = r.elderly_id
        JOIN users u ON u.id = ep.user_id
        WHERE r.status = 'missed'
          AND r.stage = 'escalated_caregiver'
          AND (
            ep.primary_caregiver_id = ?
            OR EXISTS (
              SELECT 1 FROM caregivers c
              JOIN elder_caregivers ec ON ec.caregiver_id = c.id AND ec.elderly_id = ep.id
              WHERE c.elderly_id = ep.id AND c.user_id = ? AND ec.status = 'approved'
            )
          )
        ORDER BY r.escalated_at ASC, r.id ASC
        """,
        (caregiver_user_id, caregiver_user_id),
    ).fetchall()

    now = now_ist_dt()
    out: list[dict[str, Any]] = []
    for r in rows:
        due_dt = parse_today_time_ist(r["scheduled_time"], now)
        overdue_mins = max(1, int(round((now - due_dt).total_seconds() / 60.0))) if due_dt else 0
        out.append(
            {
                "id": int(r["id"]),
                "elderly_id": int(r["elderly_id"]),
                "elder_name": r["elder_name"],
                "elder_display_name": r["elder_display_name"],
                "elder_login_code": r["elder_login_code"] or "",
                "phone": r["emergency_contact_phone"] or r["elder_phone"] or "",
                "item_type": r["item_type"],
                "item_id": int(r["item_id"]),
                "item_title": r["item_title"],
                "item_meta": r["item_meta"] or "",
                "due_date": r["due_date"],
                "scheduled_time": r["scheduled_time"],
                "scheduled_time_label": format_time_label(r["scheduled_time"]),
                "stage": r["stage"],
                "status": r["status"],
                "snooze_count": int(r["snooze_count"] or 0),
                "overdue_mins": overdue_mins,
                "escalated_at": r["escalated_at"],
            }
        )
    return out


def resolve_escalation_by_caregiver(
    conn: sqlite3.Connection,
    reminder_id: int,
    caregiver_user_id: int,
    *,
    caregiver_name: str = "Caregiver",
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    """Caregiver clicks 'Mark Assisted / Taken' to resolve an escalation & confirm the dose."""
    row = conn.execute(
        """
        SELECT r.*, ep.display_name
        FROM reminder_events r
        JOIN elderly_profiles ep ON ep.id = r.elderly_id
        WHERE r.id = ?
        LIMIT 1
        """,
        (reminder_id,),
    ).fetchone()
    if row is None:
        return {"ok": False, "status_code": 404, "error": "Escalation not found."}

    elderly_id = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, caregiver_user_id, elderly_id):
        return {"ok": False, "status_code": 403, "error": "Forbidden: escalation belongs to another family."}

    now_iso = now_ist_dt(now_ist).isoformat(timespec="seconds")
    item_type = row["item_type"]
    item_id = int(row["item_id"])
    item_title = row["item_title"]
    elder_display = row["display_name"] or "Elder"

    try:
        conn.execute("BEGIN")
        if item_type == "medicine":
            conn.execute(
                """
                UPDATE medication_schedules
                SET last_taken_status = 'confirmed', last_taken_at = ?, last_note = 'Assisted by caregiver', updated_at = ?
                WHERE id = ? AND elderly_id = ?
                """,
                (now_iso, now_iso, item_id, elderly_id),
            )
        else:
            conn.execute(
                "UPDATE tasks SET status = 'completed', completed_at = ?, updated_at = ? WHERE id = ? AND elderly_id = ?",
                (now_iso, now_iso, item_id, elderly_id),
            )

        conn.execute(
            "UPDATE reminder_events SET status = 'resolved_by_caregiver', snooze_until = NULL, last_notified_at = ? WHERE id = ?",
            (now_iso, reminder_id),
        )
        conn.execute(
            """
            UPDATE notifications
            SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?)
            WHERE related_table = 'reminder_events' AND related_record_id = ? AND is_read = 0
            """,
            (now_iso, reminder_id),
        )
        log_agent_action(
            conn,
            elderly_id=elderly_id,
            agent_name=REMINDER_AGENT_NAME,
            action_type="missed_dose_resolved_by_caregiver",
            summary=f"[{elder_display}] {caregiver_name} marked {item_title} as assisted / taken.",
            related_table="reminder_events",
            related_record_id=reminder_id,
            metadata={"elder_name": elder_display, "item_type": item_type, "item_id": item_id, "requires_approval": 0},
            created_at=now_iso,
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "status_code": 500, "error": f"Database error: {exc}"}

    return {"ok": True, "reminder_id": reminder_id, "status": "resolved_by_caregiver", "message": f"{item_title} marked assisted / taken."}
