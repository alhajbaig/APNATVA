"""Agent 7 (ACTIVE) — Grounded AI Daily Care Reports (Phase 6).

Strictly aggregates real SQLite facts for a single elderly_id & report_date,
passes ONLY that verified JSON snapshot to Groq (with strict anti-hallucination
rules), and falls back honestly to a deterministic factual summary when Groq is
unavailable or offline.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from agents import groq_client
from services.audit_logger import log_agent_action

REPORTING_AGENT_NAME = "Daily Reporting Agent"
IST = ZoneInfo("Asia/Kolkata")


def _today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def _now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def collect_daily_stats(
    conn: sqlite3.Connection, elderly_id: int, report_date: str
) -> dict[str, Any]:
    """Gather a 100% factual SQLite snapshot for the elder and target date."""
    ep = conn.execute(
        """
        SELECT ep.display_name, u.full_name, u.login_code
        FROM elderly_profiles ep
        JOIN users u ON u.id = ep.user_id
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    elder_name = ep["display_name"] if ep else "Elder"

    meds = conn.execute(
        """
        SELECT medication_name, dosage, scheduled_time_label, last_taken_status
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
        ORDER BY scheduled_time ASC
        """,
        (elderly_id,),
    ).fetchall()
    med_list = [dict(m) for m in meds]
    meds_confirmed = sum(1 for m in med_list if m["last_taken_status"] == "confirmed")
    meds_skipped = sum(1 for m in med_list if m["last_taken_status"] == "skipped")
    meds_pending = sum(1 for m in med_list if m["last_taken_status"] == "unconfirmed")

    tasks = conn.execute(
        """
        SELECT title, status, due_at
        FROM tasks
        WHERE elderly_id = ? AND status != 'draft'
        ORDER BY due_at ASC
        """,
        (elderly_id,),
    ).fetchall()
    tasks_completed = sum(1 for t in tasks if t["status"] == "completed")
    tasks_pending = sum(1 for t in tasks if t["status"] in ("pending", "in_progress"))

    appts = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM appointments
        WHERE elderly_id = ? AND status != 'draft' AND substr(appointment_at, 1, 10) = ?
        """,
        (elderly_id, report_date),
    ).fetchone()["cnt"]

    rem_missed = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM reminder_events
        WHERE elderly_id = ? AND due_date = ? AND status = 'missed'
        """,
        (elderly_id, report_date),
    ).fetchone()["cnt"]

    sos_count = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM emergency_alerts
        WHERE elderly_id = ? AND substr(triggered_at, 1, 10) = ?
        """,
        (elderly_id, report_date),
    ).fetchone()["cnt"]

    handovers_count = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM caregiver_handovers
        WHERE elderly_id = ? AND substr(handed_over_at, 1, 10) = ?
        """,
        (elderly_id, report_date),
    ).fetchone()["cnt"]

    voice_turns = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM agent_activity_logs
        WHERE elderly_id = ? AND substr(created_at, 1, 10) = ? AND agent_name LIKE '%Voice%'
        """,
        (elderly_id, report_date),
    ).fetchone()["cnt"]

    total_meds = len(med_list)
    adherence_pct = round((meds_confirmed / total_meds) * 100) if total_meds > 0 else 0

    return {
        "elder_name": elder_name,
        "report_date": report_date,
        "adherence_percent": adherence_pct,
        "medicines_total": total_meds,
        "medicines_confirmed": meds_confirmed,
        "medicines_skipped": meds_skipped,
        "medicines_pending": meds_pending,
        "medicines_detail": [
            {
                "name": m["medication_name"],
                "dosage": m["dosage"],
                "time": m["scheduled_time_label"],
                "status": m["last_taken_status"],
            }
            for m in med_list
        ],
        "tasks_completed": tasks_completed,
        "tasks_pending": tasks_pending,
        "appointments_today": int(appts or 0),
        "reminders_missed": int(rem_missed or 0),
        "sos_count": int(sos_count or 0),
        "handovers_count": int(handovers_count or 0),
        "voice_turns": int(voice_turns or 0),
    }


def _deterministic_summary(stats: dict[str, Any]) -> str:
    name = stats["elder_name"]
    mt = stats["medicines_total"]
    mc = stats["medicines_confirmed"]
    ms = stats["medicines_skipped"]
    mp = stats["medicines_pending"]
    lines = []

    if mt == 0:
        lines.append(f"No approved medicines are currently scheduled for {name} on {stats['report_date']}.")
    else:
        lines.append(
            f"{name} confirmed {mc} of {mt} approved medicine(s) ({stats['adherence_percent']}% adherence), "
            f"with {mp} pending and {ms} skipped."
        )

    lines.append(
        f"Daily routine shows {stats['tasks_completed']} completed task(s), {stats['tasks_pending']} pending, "
        f"and {stats['appointments_today']} scheduled appointment(s)."
    )

    safety_parts = []
    if stats["reminders_missed"] > 0:
        safety_parts.append(f"{stats['reminders_missed']} missed reminder escalation(s)")
    if stats["sos_count"] > 0:
        safety_parts.append(f"{stats['sos_count']} SOS alert(s)")
    if safety_parts:
        lines.append(f"Attention items recorded: {', '.join(safety_parts)}.")
    else:
        lines.append("No missed-dose escalations or SOS alerts were recorded today.")

    if stats["voice_turns"] > 0 or stats["handovers_count"] > 0:
        lines.append(
            f"Family activity logged {stats['voice_turns']} voice check-in(s) and {stats['handovers_count']} shift handover(s)."
        )
    return " ".join(lines)


def generate_daily_report(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    generated_by_user_id: int,
    report_date: str | None = None,
) -> dict[str, Any]:
    """Generate, ground, and persist a daily care report for an elder."""
    target_date = (report_date or _today_ist()).strip()[:10]
    stats = collect_daily_stats(conn, elderly_id, target_date)

    system_prompt = (
        "You are APNATVA's Daily Care Reporting Assistant. "
        "Using ONLY the exact facts and numbers in the JSON snapshot provided, return strictly a JSON object "
        "with a single key \"summary\" containing a calm, clear 3–4 sentence evening care digest for family "
        "caregivers. NEVER invent symptoms, diagnoses, doctor advice, dosages, or events not present in the "
        "snapshot. Plain prose inside \"summary\" — no markdown, no bullet points."
    )
    user_payload = json.dumps(stats, ensure_ascii=False)
    groq_res = groq_client.generate_reply(system_prompt, f"JSON snapshot:\n{user_payload}")

    summary_text = ""
    model_used = "deterministic_fallback"
    if groq_res.get("ok") and (groq_res.get("content") or "").strip():
        raw = groq_res["content"].strip()
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("summary"), str) and parsed["summary"].strip():
                summary_text = parsed["summary"].strip()
        except json.JSONDecodeError:
            summary_text = raw
        if summary_text:
            model_used = str(groq_res.get("model") or "groq")

    if not summary_text:
        summary_text = _deterministic_summary(stats)
        model_used = "deterministic_fallback"

    now = _now_iso()
    stats_json = json.dumps(stats, ensure_ascii=False)
    conn.execute(
        """
        INSERT INTO daily_reports (elderly_id, report_date, summary_text, stats_json, model_used, generated_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(elderly_id, report_date) DO UPDATE SET
            summary_text = excluded.summary_text,
            stats_json = excluded.stats_json,
            model_used = excluded.model_used,
            generated_by = excluded.generated_by,
            created_at = excluded.created_at
        """,
        (elderly_id, target_date, summary_text, stats_json, model_used, generated_by_user_id, now),
    )
    log_agent_action(
        conn,
        elderly_id=elderly_id,
        agent_name=REPORTING_AGENT_NAME,
        action_type="daily_report_generated",
        summary=f"[{stats['elder_name']}] Daily care report generated for {target_date} ({model_used}).",
        related_table="daily_reports",
        metadata={"report_date": target_date, "model_used": model_used, "requires_approval": 0},
        created_at=now,
    )
    conn.commit()

    return {
        "ok": True,
        "report": {
            "elderly_id": elderly_id,
            "report_date": target_date,
            "summary_text": summary_text,
            "stats": stats,
            "model_used": model_used,
            "created_at": now,
        },
    }


def list_reports_for_elder(conn: sqlite3.Connection, elderly_id: int, limit: int = 14) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT r.id, r.elderly_id, r.report_date, r.summary_text, r.stats_json,
               r.model_used, r.created_at, u.full_name AS generated_by_name
        FROM daily_reports r
        LEFT JOIN users u ON u.id = r.generated_by
        WHERE r.elderly_id = ?
        ORDER BY r.report_date DESC, r.id DESC
        LIMIT ?
        """,
        (elderly_id, max(1, min(60, int(limit)))),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            stats = json.loads(r["stats_json"] or "{}")
        except json.JSONDecodeError:
            stats = {}
        out.append(
            {
                "id": int(r["id"]),
                "elderly_id": int(r["elderly_id"]),
                "report_date": r["report_date"],
                "summary_text": r["summary_text"],
                "stats": stats,
                "model_used": r["model_used"],
                "generated_by_name": r["generated_by_name"] or "Caregiver",
                "created_at": r["created_at"],
            }
        )
    return out
