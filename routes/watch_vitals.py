"""Isolated Smartwatch Live Vitals & Safety Escalation blueprint.

Additive only: creates `watch_vitals` via `CREATE TABLE IF NOT EXISTS` without
altering or dropping any existing APNATVA table or modifying existing SOS routes.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request

from agents import emergency_agent
from database.db import get_db
from services.audit_logger import log_agent_action
from services.auth_helpers import (
    get_authorized_elder_id,
    get_elder_by_id,
    login_required,
    role_required,
)
from services.notifier import notify_all_caregivers

watch_vitals_bp = Blueprint("watch_vitals", __name__)

IST = ZoneInfo("Asia/Kolkata")
WATCH_AGENT_NAME = "Smartwatch Vitals Monitor"

HIGH_BPM_THRESHOLD = 120
LOW_BPM_THRESHOLD = 48
INACTIVITY_FREEZE_SECONDS = 15 * 60  # 15 minutes
ALERT_DEDUP_SECONDS = 120
INACTIVITY_DEDUP_SECONDS = 15 * 60

VALID_CONNECTION_STATES = frozenset({"connected", "disconnected", "simulated"})


def ensure_watch_vitals_table(conn: sqlite3.Connection) -> None:
    """Create `watch_vitals` safely if it does not already exist."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watch_vitals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            elder_id INTEGER,
            bpm INTEGER,
            steps INTEGER DEFAULT 0,
            battery_level INTEGER,
            device_name TEXT,
            connection_state TEXT,
            status TEXT,
            created_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_watch_vitals_elder_id
        ON watch_vitals(elder_id, id DESC)
        """
    )
    conn.commit()


def _parse_int(value: Any, *, min_val: int, max_val: int) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    if parsed < min_val or parsed > max_val:
        return None
    return parsed


def _parse_iso_ist(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _recently_notified(
    conn: sqlite3.Connection,
    elder_id: int,
    notif_type: str,
    window_seconds: int,
    now_dt: datetime,
) -> bool:
    """Prevent duplicate alert spam within a short cooldown window."""
    cutoff_iso = (now_dt - timedelta(seconds=window_seconds)).isoformat(timespec="seconds")
    row = conn.execute(
        """
        SELECT 1
        FROM notifications
        WHERE elderly_id = ?
          AND COALESCE(recipient_role, 'caregiver') = 'caregiver'
          AND notif_type = ?
          AND created_at >= ?
        LIMIT 1
        """,
        (int(elder_id), notif_type, cutoff_iso),
    ).fetchone()
    return row is not None


def _is_bpm_frozen_15m(
    conn: sqlite3.Connection,
    elder_id: int,
    bpm: int,
    steps: int,
    now_dt: datetime,
) -> bool:
    """Return True if BPM and steps have remained identical for > 15 continuous minutes."""
    rows = conn.execute(
        """
        SELECT bpm, steps, connection_state, created_at
        FROM watch_vitals
        WHERE elder_id = ?
          AND connection_state IN ('connected', 'simulated')
          AND bpm IS NOT NULL
          AND bpm > 0
        ORDER BY id DESC
        LIMIT 250
        """,
        (int(elder_id),),
    ).fetchall()
    if not rows:
        return False

    oldest_matching_dt: datetime | None = None
    for row in rows:
        row_bpm = row["bpm"]
        row_steps = int(row["steps"] or 0)
        if row_bpm is None or int(row_bpm) != bpm or row_steps != steps:
            break
        row_dt = _parse_iso_ist(row["created_at"])
        if row_dt is None:
            break
        oldest_matching_dt = row_dt

    if oldest_matching_dt is None:
        return False
    return (now_dt - oldest_matching_dt).total_seconds() > INACTIVITY_FREEZE_SECONDS


@watch_vitals_bp.route("/api/elderly/vitals/update", methods=["POST"])
@login_required
def update_watch_vitals():
    """Ingest smartwatch vitals & run deterministic safety escalation checks."""
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    ensure_watch_vitals_table(conn)

    requested_elder_id = payload.get("elder_id")
    elder_id, err_status, err_msg = get_authorized_elder_id(conn, requested_elder_id)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if elder_id is None:
        return jsonify({"ok": False, "error": "No elder profile associated with this account."}), 404

    elder = get_elder_by_id(conn, int(elder_id))
    elder_name = (
        (elder.get("full_name") or elder.get("display_name") or "Resident")
        if elder
        else "Resident"
    )

    bpm = _parse_int(payload.get("bpm"), min_val=0, max_val=260)
    steps = _parse_int(payload.get("steps"), min_val=0, max_val=250000)
    if steps is None:
        steps = 0
    battery_level = _parse_int(payload.get("battery_level"), min_val=0, max_val=100)
    device_name = str(payload.get("device_name") or "Smartwatch").strip()[:80] or "Smartwatch"

    raw_state = str(payload.get("connection_state") or "connected").strip().lower()
    connection_state = raw_state if raw_state in VALID_CONNECTION_STATES else "connected"
    manual_sos = bool(payload.get("manual_sos", False))

    now_dt = datetime.now(IST)
    now_iso = now_dt.isoformat(timespec="seconds")

    prev_row = conn.execute(
        """
        SELECT id, bpm, steps, battery_level, device_name, connection_state, status, created_at
        FROM watch_vitals
        WHERE elder_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (int(elder_id),),
    ).fetchone()

    # Carry forward last known battery % when an HR packet omits it on an active link.
    if battery_level is None and prev_row is not None and prev_row["battery_level"] is not None:
        if connection_state in {"connected", "disconnected"}:
            battery_level = int(prev_row["battery_level"])

    status = "normal"
    alert_triggered = False
    notif_to_send: dict[str, Any] | None = None
    audit_summary: str | None = None

    if manual_sos:
        status = "wrist_sos"
        alert_triggered = True
    elif connection_state == "disconnected":
        if prev_row is not None and str(prev_row["connection_state"]) == "connected":
            status = "inactivity_alert"
            if not _recently_notified(
                conn, int(elder_id), "watch_inactivity", ALERT_DEDUP_SECONDS, now_dt
            ):
                alert_triggered = True
                notif_to_send = {
                    "notif_type": "watch_inactivity",
                    "priority": "high",
                    "title": f"Check-In Needed — {elder_name}",
                    "message": f"Check-In Needed: {elder_name}'s watch stopped reporting vitals",
                }
                audit_summary = f"Watch '{device_name}' disconnected suddenly for {elder_name}."
    elif bpm is not None and bpm > HIGH_BPM_THRESHOLD:
        status = "high_hr"
        prev_bpm = int(prev_row["bpm"]) if (prev_row and prev_row["bpm"] is not None) else None
        if prev_bpm is not None and prev_bpm > HIGH_BPM_THRESHOLD:
            if not _recently_notified(
                conn, int(elder_id), "watch_high_hr", ALERT_DEDUP_SECONDS, now_dt
            ):
                alert_triggered = True
                notif_to_send = {
                    "notif_type": "watch_high_hr",
                    "priority": "urgent",
                    "title": f"High Heart Rate — {elder_name}",
                    "message": f"Urgent Vitals Alert: {elder_name} heart rate is {bpm} BPM",
                }
                audit_summary = (
                    f"Consecutive high heart rate detected for {elder_name}: {prev_bpm} -> {bpm} BPM."
                )
    elif bpm is not None and 0 < bpm < LOW_BPM_THRESHOLD:
        status = "low_hr"
        prev_bpm = int(prev_row["bpm"]) if (prev_row and prev_row["bpm"] is not None) else None
        if prev_bpm is not None and 0 < prev_bpm < LOW_BPM_THRESHOLD:
            if not _recently_notified(
                conn, int(elder_id), "watch_low_hr", ALERT_DEDUP_SECONDS, now_dt
            ):
                alert_triggered = True
                notif_to_send = {
                    "notif_type": "watch_low_hr",
                    "priority": "urgent",
                    "title": f"Low Heart Rate — {elder_name}",
                    "message": f"Urgent Vitals Alert: {elder_name} heart rate is {bpm} BPM",
                }
                audit_summary = (
                    f"Consecutive low heart rate detected for {elder_name}: {prev_bpm} -> {bpm} BPM."
                )
    elif bpm is not None and bpm > 0 and connection_state in {"connected", "simulated"}:
        if _is_bpm_frozen_15m(conn, int(elder_id), bpm, steps, now_dt):
            status = "inactivity_alert"
            if not _recently_notified(
                conn, int(elder_id), "watch_inactivity", INACTIVITY_DEDUP_SECONDS, now_dt
            ):
                alert_triggered = True
                notif_to_send = {
                    "notif_type": "watch_inactivity",
                    "priority": "high",
                    "title": f"Check-In Needed — {elder_name}",
                    "message": f"Check-In Needed: {elder_name}'s watch stopped reporting vitals",
                }
                audit_summary = (
                    f"Inactivity detected for {elder_name}: BPM ({bpm}) and steps ({steps}) "
                    "unchanged for >15 minutes."
                )

    cur = conn.execute(
        """
        INSERT INTO watch_vitals
            (elder_id, bpm, steps, battery_level, device_name, connection_state, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(elder_id),
            bpm,
            steps,
            battery_level,
            device_name,
            connection_state,
            status,
            now_iso,
        ),
    )
    record_id = int(cur.lastrowid)

    if notif_to_send is not None:
        notify_all_caregivers(
            conn,
            elderly_id=int(elder_id),
            notification_type="system",
            notif_type=notif_to_send["notif_type"],
            title=notif_to_send["title"],
            message=notif_to_send["message"],
            priority=notif_to_send["priority"],
            related_table="watch_vitals",
            related_record_id=record_id,
            created_at=now_iso,
        )
        if audit_summary:
            log_agent_action(
                conn,
                elderly_id=int(elder_id),
                agent_name=WATCH_AGENT_NAME,
                action_type=status,
                summary=audit_summary,
                related_table="watch_vitals",
                related_record_id=record_id,
                metadata={
                    "bpm": bpm,
                    "steps": steps,
                    "battery_level": battery_level,
                    "device_name": device_name,
                    "connection_state": connection_state,
                },
                status="escalated",
            )
    conn.commit()

    # Manual Watch SOS triggers the exact existing deterministic SOS helper.
    if manual_sos:
        sos_res = emergency_agent.trigger_sos(
            conn,
            int(elder_id),
            source="sos_button",
            message=f"Urgent: Watch SOS triggered by {elder_name}",
            severity="critical",
        )
        alert_triggered = bool(sos_res.get("ok"))

    return (
        jsonify(
            {
                "ok": True,
                "status": status,
                "alert_triggered": alert_triggered,
                "latest_bpm": bpm,
                "battery_level": battery_level,
            }
        ),
        200,
    )


@watch_vitals_bp.route("/api/caregiver/vitals/latest", methods=["GET"])
@role_required("caregiver")
def get_latest_watch_vitals():
    """Return latest watch vitals + last 20 BPM points for caregiver sparkline."""
    conn = get_db()
    ensure_watch_vitals_table(conn)

    requested_elder_id = request.args.get("elder_id")
    elder_id, err_status, err_msg = get_authorized_elder_id(conn, requested_elder_id)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if elder_id is None:
        return (
            jsonify(
                {
                    "ok": True,
                    "elder_id": None,
                    "has_data": False,
                    "bpm": None,
                    "steps": 0,
                    "battery_level": None,
                    "device_name": None,
                    "connection_state": "disconnected",
                    "status": "normal",
                    "last_seen_seconds_ago": None,
                    "history": [],
                }
            ),
            200,
        )

    latest = conn.execute(
        """
        SELECT id, bpm, steps, battery_level, device_name, connection_state, status, created_at
        FROM watch_vitals
        WHERE elder_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (int(elder_id),),
    ).fetchone()

    if latest is None:
        return (
            jsonify(
                {
                    "ok": True,
                    "elder_id": int(elder_id),
                    "has_data": False,
                    "bpm": None,
                    "steps": 0,
                    "battery_level": None,
                    "device_name": None,
                    "connection_state": "disconnected",
                    "status": "normal",
                    "last_seen_seconds_ago": None,
                    "history": [],
                }
            ),
            200,
        )

    history_rows = conn.execute(
        """
        SELECT bpm, status, created_at
        FROM watch_vitals
        WHERE elder_id = ?
          AND bpm IS NOT NULL
          AND bpm > 0
        ORDER BY id DESC
        LIMIT 20
        """,
        (int(elder_id),),
    ).fetchall()
    history = [
        {
            "bpm": int(r["bpm"]),
            "status": str(r["status"] or "normal"),
            "created_at": str(r["created_at"] or ""),
        }
        for r in reversed(history_rows)
    ]

    latest_dt = _parse_iso_ist(latest["created_at"])
    last_seen_seconds_ago = (
        max(0, int((datetime.now(IST) - latest_dt).total_seconds()))
        if latest_dt is not None
        else None
    )

    return (
        jsonify(
            {
                "ok": True,
                "elder_id": int(elder_id),
                "has_data": True,
                "bpm": int(latest["bpm"]) if latest["bpm"] is not None else None,
                "steps": int(latest["steps"] or 0),
                "battery_level": (
                    int(latest["battery_level"]) if latest["battery_level"] is not None else None
                ),
                "device_name": latest["device_name"] or "Smartwatch",
                "connection_state": latest["connection_state"] or "disconnected",
                "status": latest["status"] or "normal",
                "created_at": latest["created_at"],
                "last_seen_seconds_ago": last_seen_seconds_ago,
                "history": history,
            }
        ),
        200,
    )


def _compute_hr_insight(
    *,
    days: int,
    total_readings: int,
    resting_estimate: int | None,
    high_hr_events: int,
    low_hr_events: int,
) -> str:
    if total_readings == 0 or resting_estimate is None:
        return "No heart rate readings recorded yet. Connect the smartwatch on the Elder Dashboard."

    if resting_estimate > HIGH_BPM_THRESHOLD:
        band = "High"
    elif resting_estimate > 100:
        band = "Elevated"
    elif resting_estimate < 60:
        band = "Low"
    else:
        band = "Normal"

    window_label = "last 24 hours" if days == 1 else f"last {days} days"
    if high_hr_events == 0 and low_hr_events == 0:
        return f"Average resting pulse is {resting_estimate} BPM ({band}). 0 critical spikes in the {window_label}."

    parts: list[str] = []
    if high_hr_events:
        parts.append(f"{high_hr_events} high spike{'s' if high_hr_events != 1 else ''} (>120 BPM)")
    if low_hr_events:
        parts.append(f"{low_hr_events} low dip{'s' if low_hr_events != 1 else ''} (<48 BPM)")
    return (
        f"Average resting pulse is {resting_estimate} BPM ({band}). "
        f"{' and '.join(parts)} in the {window_label}."
    )


@watch_vitals_bp.route("/api/caregiver/vitals/analytics", methods=["GET"])
@role_required("caregiver")
def get_watch_vitals_analytics():
    """Read-only Heart Rate Analytics summary, zones, daily trend & clinical insight."""
    conn = get_db()
    ensure_watch_vitals_table(conn)

    requested_elder_id = request.args.get("elder_id")
    elder_id, err_status, err_msg = get_authorized_elder_id(conn, requested_elder_id)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status

    try:
        days = int(request.args.get("days", 7))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(30, days))

    empty_zones = {
        "low": {"count": 0, "percent": 0.0, "label": "< 60 BPM"},
        "normal": {"count": 0, "percent": 0.0, "label": "60–100 BPM"},
        "elevated": {"count": 0, "percent": 0.0, "label": "101–120 BPM"},
        "high": {"count": 0, "percent": 0.0, "label": "> 120 BPM"},
    }
    empty_summary = {
        "avg_bpm": None,
        "min_bpm": None,
        "max_bpm": None,
        "resting_estimate": None,
        "total_readings": 0,
        "high_hr_events": 0,
        "low_hr_events": 0,
    }
    empty_insight = "No heart rate readings recorded yet. Connect the smartwatch on the Elder Dashboard."

    if elder_id is None:
        return (
            jsonify(
                {
                    "ok": True,
                    "elder_id": None,
                    "days": days,
                    "summary": empty_summary,
                    "zones": empty_zones,
                    "daily_trend": [],
                    "insight": empty_insight,
                }
            ),
            200,
        )

    cutoff_iso = (datetime.now(IST) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = conn.execute(
        """
        SELECT bpm, created_at
        FROM watch_vitals
        WHERE elder_id = ?
          AND bpm IS NOT NULL
          AND bpm > 0
          AND created_at >= ?
        ORDER BY created_at ASC, id ASC
        """,
        (int(elder_id), cutoff_iso),
    ).fetchall()

    if not rows:
        return (
            jsonify(
                {
                    "ok": True,
                    "elder_id": int(elder_id),
                    "days": days,
                    "summary": empty_summary,
                    "zones": empty_zones,
                    "daily_trend": [],
                    "insight": empty_insight,
                }
            ),
            200,
        )

    bpms: list[int] = []
    zone_counts = {"low": 0, "normal": 0, "elevated": 0, "high": 0}
    daily_buckets: dict[str, list[int]] = {}
    high_hr_events = 0
    low_hr_events = 0

    for row in rows:
        bpm = int(row["bpm"])
        bpms.append(bpm)

        if bpm < 60:
            zone_counts["low"] += 1
        elif bpm <= 100:
            zone_counts["normal"] += 1
        elif bpm <= 120:
            zone_counts["elevated"] += 1
        else:
            zone_counts["high"] += 1

        if bpm > HIGH_BPM_THRESHOLD:
            high_hr_events += 1
        if bpm < LOW_BPM_THRESHOLD:
            low_hr_events += 1

        raw_ts = str(row["created_at"] or "")
        day_key = raw_ts[:10] if len(raw_ts) >= 10 else datetime.now(IST).date().isoformat()
        daily_buckets.setdefault(day_key, []).append(bpm)

    total = len(bpms)
    sorted_bpms = sorted(bpms)
    lower_slice = sorted_bpms[: max(1, total // 3)]
    resting_estimate = int(round(sum(lower_slice) / len(lower_slice)))
    avg_bpm = int(round(sum(bpms) / total))
    min_bpm = sorted_bpms[0]
    max_bpm = sorted_bpms[-1]

    zones = {
        "low": {
            "count": zone_counts["low"],
            "percent": round((zone_counts["low"] / total) * 100, 1),
            "label": "< 60 BPM",
        },
        "normal": {
            "count": zone_counts["normal"],
            "percent": round((zone_counts["normal"] / total) * 100, 1),
            "label": "60–100 BPM",
        },
        "elevated": {
            "count": zone_counts["elevated"],
            "percent": round((zone_counts["elevated"] / total) * 100, 1),
            "label": "101–120 BPM",
        },
        "high": {
            "count": zone_counts["high"],
            "percent": round((zone_counts["high"] / total) * 100, 1),
            "label": "> 120 BPM",
        },
    }

    daily_trend = [
        {
            "date": day_key,
            "avg_bpm": int(round(sum(vals) / len(vals))),
            "min_bpm": min(vals),
            "max_bpm": max(vals),
            "count": len(vals),
        }
        for day_key, vals in sorted(daily_buckets.items())
    ]

    insight = _compute_hr_insight(
        days=days,
        total_readings=total,
        resting_estimate=resting_estimate,
        high_hr_events=high_hr_events,
        low_hr_events=low_hr_events,
    )

    return (
        jsonify(
            {
                "ok": True,
                "elder_id": int(elder_id),
                "days": days,
                "summary": {
                    "avg_bpm": avg_bpm,
                    "min_bpm": min_bpm,
                    "max_bpm": max_bpm,
                    "resting_estimate": resting_estimate,
                    "total_readings": total,
                    "high_hr_events": high_hr_events,
                    "low_hr_events": low_hr_events,
                },
                "zones": zones,
                "daily_trend": daily_trend,
                "insight": insight,
            }
        ),
        200,
    )
