"""Deterministic Background Scheduler (APScheduler, IST Asia/Kolkata).

Jobs:
1. evaluate_due_reminders      -> every 15 seconds (Phase 5 reminder ladder)
2. run_nightly_daily_reports   -> cron daily at 21:00 IST (Phase 7 grounded reports)
3. check_unanswered_sos        -> every 3 minutes (Phase 7 SOS re-alert follow-up)

Guards:
- Explicit Asia/Kolkata timezone via ZoneInfo.
- Prevents duplicate threads under Flask/Werkzeug debug reloader.
- Skips thread start when app.config['TESTING'] is True.
"""

from __future__ import annotations

import atexit
import logging
import os
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask

from agents import reporting_agent
from agents.reminder_escalation_agent import evaluate_due_reminders
from database.db import get_connection
from services.audit_logger import log_agent_action
from services.notifier import notify_all_caregivers

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
POLL_INTERVAL_SECONDS = 15
SOS_REALERT_INTERVAL_MINS = 3

_scheduler: BackgroundScheduler | None = None
_scheduler_lock = threading.Lock()


def is_scheduler_running() -> bool:
    """Return True if the singleton APScheduler instance is actively running."""
    return bool(_scheduler is not None and _scheduler.running)


def _run_reminder_tick(db_path: str) -> None:
    conn = None
    try:
        conn = get_connection(db_path)
        evaluate_due_reminders(conn)
    except Exception:
        logger.exception("APNATVA reminder scheduler tick failed.")
    finally:
        if conn is not None:
            conn.close()


def run_nightly_daily_reports(db_path: str, *, report_date: str | None = None) -> int:
    """Generate grounded daily care reports for every elder with >=1 approved caregiver."""
    conn = None
    generated = 0
    try:
        conn = get_connection(db_path)
        target_date = report_date or datetime.now(IST).date().isoformat()
        elders = conn.execute(
            """
            SELECT DISTINCT ep.id, ep.display_name
            FROM elderly_profiles ep
            JOIN elder_caregivers ec ON ec.elderly_id = ep.id
            WHERE ec.status = 'approved'
            ORDER BY ep.id ASC
            """
        ).fetchall()
        for el in elders:
            eid = int(el["id"])
            elder_name = el["display_name"] or "Elder"
            try:
                res = reporting_agent.generate_daily_report(
                    conn,
                    elderly_id=eid,
                    generated_by_user_id=None,
                    report_date=target_date,
                )
                if res.get("ok"):
                    notify_all_caregivers(
                        conn,
                        elderly_id=eid,
                        notification_type="system",
                        notif_type="daily_report_ready",
                        title=f"[{elder_name}] Daily Care Summary Ready",
                        message=f"Today's care summary for {elder_name} is ready to review.",
                        channel="in_app",
                        priority="normal",
                        related_table="daily_reports",
                        related_record_id=eid,
                    )
                    conn.commit()
                    generated += 1
            except Exception:
                logger.warning("Nightly report failed for elderly_id=%s; skipping safely.", eid, exc_info=True)
    except Exception:
        logger.exception("APNATVA nightly reports job failed.")
    finally:
        if conn is not None:
            conn.close()
    return generated


def check_unanswered_sos(db_path: str, *, now_dt: datetime | None = None) -> int:
    """Re-alert all approved caregivers if any active SOS sits unanswered > 3 minutes."""
    conn = None
    realerted = 0
    try:
        conn = get_connection(db_path)
        now = (now_dt.astimezone(IST) if (now_dt and now_dt.tzinfo) else (now_dt.replace(tzinfo=IST) if now_dt else datetime.now(IST)))
        now_iso = now.isoformat(timespec="seconds")

        active_rows = conn.execute(
            """
            SELECT ea.id, ea.elderly_id, ea.message, ea.triggered_at, ep.display_name
            FROM emergency_alerts ea
            JOIN elderly_profiles ep ON ep.id = ea.elderly_id
            WHERE ea.status = 'active'
            """
        ).fetchall()

        for row in active_rows:
            try:
                trig = datetime.fromisoformat(str(row["triggered_at"]).replace("Z", "+00:00"))
                if trig.tzinfo is None:
                    trig = trig.replace(tzinfo=IST)
                else:
                    trig = trig.astimezone(IST)
            except ValueError:
                continue

            age_mins = (now - trig).total_seconds() / 60.0
            if age_mins < SOS_REALERT_INTERVAL_MINS:
                continue

            alert_id = int(row["id"])
            elderly_id = int(row["elderly_id"])
            elder_name = row["display_name"] or "Elder"

            # Dedup: at most one re-alert per 3-minute window
            last_log = conn.execute(
                """
                SELECT created_at FROM agent_activity_logs
                WHERE related_table = 'emergency_alerts'
                  AND related_record_id = ?
                  AND action_type = 'sos_unanswered_realert'
                ORDER BY id DESC LIMIT 1
                """,
                (alert_id,),
            ).fetchone()
            if last_log and last_log["created_at"]:
                try:
                    last_dt = datetime.fromisoformat(str(last_log["created_at"]).replace("Z", "+00:00"))
                    if last_dt.tzinfo is None:
                        last_dt = last_dt.replace(tzinfo=IST)
                    if (now - last_dt.astimezone(IST)).total_seconds() / 60.0 < SOS_REALERT_INTERVAL_MINS - 0.15:
                        continue
                except ValueError:
                    pass

            mins_lbl = max(3, int(round(age_mins)))
            notify_all_caregivers(
                conn,
                elderly_id=elderly_id,
                notification_type="emergency",
                notif_type="sos",
                title=f"URGENT RE-ALERT: {elder_name} SOS ({mins_lbl}m unanswered)",
                message=f"SOS alert #{alert_id} is still unacknowledged after {mins_lbl} minutes: {row['message']}",
                channel="in_app",
                priority="urgent",
                related_table="emergency_alerts",
                related_record_id=alert_id,
                created_at=now_iso,
            )
            log_agent_action(
                conn,
                elderly_id=elderly_id,
                agent_name="Emergency Response Agent",
                action_type="sos_unanswered_realert",
                summary=f"[{elder_name}] Re-alerted approved care team: SOS #{alert_id} unanswered for {mins_lbl} min.",
                related_table="emergency_alerts",
                related_record_id=alert_id,
                metadata={"alert_id": alert_id, "unanswered_mins": mins_lbl, "requires_approval": 1},
                status="escalated",
                created_at=now_iso,
            )
            conn.commit()
            realerted += 1
    except Exception:
        logger.exception("APNATVA unanswered SOS check failed.")
    finally:
        if conn is not None:
            conn.close()
    return realerted


def start_scheduler(app: Flask) -> bool:
    """Start the singleton IST APScheduler engine safely (no reloader duplicates)."""
    global _scheduler

    if app.config.get("TESTING"):
        return False

    if (app.debug or app.config.get("DEBUG")) and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return False

    with _scheduler_lock:
        if _scheduler is not None and _scheduler.running:
            return False

        db_path = str(app.config["DATABASE_PATH"])
        sched = BackgroundScheduler(timezone=IST, daemon=True)
        sched.add_job(
            _run_reminder_tick,
            trigger="interval",
            seconds=POLL_INTERVAL_SECONDS,
            args=[db_path],
            id="apnatva_reminder_escalation_job",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        sched.add_job(
            run_nightly_daily_reports,
            trigger="cron",
            hour=21,
            minute=0,
            args=[db_path],
            id="apnatva_nightly_daily_reports_job",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        sched.add_job(
            check_unanswered_sos,
            trigger="interval",
            minutes=SOS_REALERT_INTERVAL_MINS,
            args=[db_path],
            id="apnatva_sos_realert_job",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        sched.start()
        _scheduler = sched
        atexit.register(stop_scheduler)
        logger.info("APNATVA scheduler started (IST: 15s reminders, 21:00 nightly reports, 3m SOS re-alert).")
        return True


def stop_scheduler() -> None:
    """Gracefully shut down the background scheduler if running."""
    global _scheduler
    with _scheduler_lock:
        if _scheduler is not None:
            try:
                if _scheduler.running:
                    _scheduler.shutdown(wait=False)
            except Exception:
                pass
            _scheduler = None
