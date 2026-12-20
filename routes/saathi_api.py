"""Phase 8 — SAATHI Hardware Node REST API Blueprint (ESP32 Wi-Fi HTTP Polling).

Read-only endpoint polled every 1500ms by iot/saathi_node/saathi_node.ino:
- GET /api/saathi/state?code=APN-XXXX

Strict Priority Order:
1. sos          (active emergency_alerts)              -> buzzer: true,  led: blink_fast
2. reminder     (active reminder_events today IST)     -> buzzer: false, led: solid
3. voice        (LATEST_VOICE_TEXT within last 15s)    -> buzzer: false, led: off
4. notification (new unread elder notif last 10s)      -> buzzer: false, led: blink_once
5. idle         (default calm ready state)             -> buzzer: false, led: off

Zero DHT11 / temperature / humidity sensor code.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request

from database.db import get_db

saathi_api_bp = Blueprint("saathi_api", __name__)
IST = ZoneInfo("Asia/Kolkata")

VOICE_TTL_SECONDS = 15.0
NOTIF_TTL_SECONDS = 10.0

_VOICE_LOCK = threading.Lock()
# Maps elderly_id -> (unix_timestamp, latest_short_reply_text)
LATEST_VOICE_TEXT: dict[int, tuple[float, str]] = {}


def _oled_safe_text(raw: str | None, max_len: int = 84, fallback: str = "") -> str:
    """Keep text crisp and printable for standard ASCII 128x64 SSD1306 GFX font."""
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not text:
        return fallback
    ascii_only = re.sub(r"[^\x20-\x7E]", " ", text)
    ascii_only = re.sub(r"\s+", " ", ascii_only).strip()
    # If text was mostly non-ASCII (e.g. pure Devanagari script), use clean readable fallback
    if len(ascii_only) < 2:
        return fallback or "Namaste!"
    if len(ascii_only) > max_len:
        return ascii_only[: max_len - 3].rstrip() + "..."
    return ascii_only


def set_latest_voice_text(elderly_id: int | None, reply_text: str | None) -> None:
    """Store latest short spoken Voice Companion reply for OLED live mirroring."""
    if not elderly_id or not reply_text:
        return
    clean = _oled_safe_text(reply_text, max_len=84, fallback="Speaking reply...")
    with _VOICE_LOCK:
        LATEST_VOICE_TEXT[int(elderly_id)] = (time.time(), clean)


def get_latest_voice_text(elderly_id: int, max_age_seconds: float = VOICE_TTL_SECONDS) -> str | None:
    """Return latest voice text if recorded within max_age_seconds, else None."""
    with _VOICE_LOCK:
        entry = LATEST_VOICE_TEXT.get(int(elderly_id))
    if not entry:
        return None
    ts, text = entry
    if (time.time() - ts) <= max_age_seconds:
        return text
    return None


def _parse_local_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            return dt.astimezone(IST).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def _build_sync_payload(conn, elderly_id: int) -> dict:
    """Additive offline-fallback fields for ESP32 NVS cache & local IST clock."""
    rows = conn.execute(
        """
        SELECT medication_name, scheduled_time, last_taken_status
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
        ORDER BY scheduled_time ASC, id ASC
        LIMIT 12
        """,
        (elderly_id,),
    ).fetchall()
    schedule = [
        {
            "name": _oled_safe_text(r["medication_name"], max_len=18, fallback="Medicine"),
            "time": str(r["scheduled_time"] or "09:00")[:5],
            "taken": r["last_taken_status"] == "confirmed",
        }
        for r in rows
    ]
    return {
        "server_epoch": int(time.time()),
        "tz_offset": 19800,
        "schedule": schedule,
    }


@saathi_api_bp.get("/api/saathi/state")
def api_saathi_state():
    code = str(request.args.get("code") or "").strip().upper()
    if not code:
        return jsonify({"ok": False, "error": "Missing 'code' query parameter (e.g., ?code=APN-XXXX)."}), 400

    conn = get_db()
    elder = conn.execute(
        """
        SELECT ep.id AS elderly_id, ep.display_name, u.full_name, u.login_code
        FROM users u
        JOIN elderly_profiles ep ON ep.user_id = u.id
        WHERE UPPER(u.login_code) = UPPER(?) AND u.role = 'elderly' AND u.is_active = 1
        LIMIT 1
        """,
        (code,),
    ).fetchone()
    if elder is None:
        return jsonify({"ok": False, "error": f"No active elder found for code '{code}'."}), 404

    elderly_id = int(elder["elderly_id"])
    display_name = _oled_safe_text(elder["display_name"] or elder["full_name"], max_len=20, fallback="Elder")
    today_ist = datetime.now(IST).date().isoformat()
    sync_fields = _build_sync_payload(conn, elderly_id)

    # 1. PRIORITY 1: Active SOS Emergency Alert
    sos = conn.execute(
        """
        SELECT id FROM emergency_alerts
        WHERE elderly_id = ? AND status = 'active'
        ORDER BY triggered_at DESC, id DESC
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    if sos is not None:
        return (
            jsonify(
                {
                    "ok": True,
                    "mode": "sos",
                    "buzzer": True,
                    "led": "blink_fast",
                    "line1": "EMERGENCY SOS",
                    "line2": "Alert Sent!",
                    **sync_fields,
                }
            ),
            200,
        )

    # 2. PRIORITY 2: Active Medicine / Task Reminder (Stage 1 or Stage 2)
    rem = conn.execute(
        """
        SELECT item_type, item_title, item_meta
        FROM reminder_events
        WHERE elderly_id = ? AND due_date = ? AND status = 'active'
        ORDER BY CASE WHEN stage = 'due_2' THEN 0 ELSE 1 END, id ASC
        LIMIT 1
        """,
        (elderly_id, today_ist),
    ).fetchone()
    if rem is not None:
        is_med = rem["item_type"] == "medicine"
        short_title = _oled_safe_text(rem["item_title"], max_len=20, fallback="Medicine")
        return (
            jsonify(
                {
                    "ok": True,
                    "mode": "reminder",
                    "buzzer": False,
                    "led": "solid",
                    "line1": "TIME FOR MED" if is_med else "TIME FOR TASK",
                    "line2": short_title,
                    **sync_fields,
                }
            ),
            200,
        )

    # 3. PRIORITY 3: Recent Voice Companion Reply (last 15 seconds)
    voice_text = get_latest_voice_text(elderly_id, max_age_seconds=VOICE_TTL_SECONDS)
    if voice_text:
        return (
            jsonify(
                {
                    "ok": True,
                    "mode": "voice",
                    "buzzer": False,
                    "led": "off",
                    "line1": "SAATHI SAYS:",
                    "line2": voice_text,
                    **sync_fields,
                }
            ),
            200,
        )

    # 4. PRIORITY 4: New Unread Elder Notification (last 10 seconds)
    notif = conn.execute(
        """
        SELECT id, title, created_at
        FROM notifications
        WHERE elderly_id = ? AND recipient_role = 'elderly' AND is_read = 0
        ORDER BY id DESC
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    if notif is not None:
        dt = _parse_local_dt(notif["created_at"])
        if dt is not None:
            age_secs = (datetime.now() - dt).total_seconds()
            if -2.0 <= age_secs <= NOTIF_TTL_SECONDS:
                return (
                    jsonify(
                        {
                            "ok": True,
                            "mode": "notification",
                            "buzzer": False,
                            "led": "blink_once",
                            "notif_id": int(notif["id"]),
                            "line1": "NEW UPDATE",
                            "line2": _oled_safe_text(notif["title"], max_len=28, fallback="Check APNATVA"),
                            **sync_fields,
                        }
                    ),
                    200,
                )

    # 5. PRIORITY 5: Idle Ready State (IST Greeting + Next Upcoming Medicine)
    now_ist = datetime.now(IST)
    hr = now_ist.hour
    if 5 <= hr < 12:
        greeting = "Good Morning"
    elif 12 <= hr < 17:
        greeting = "Good Afternoon"
    elif 17 <= hr < 21:
        greeting = "Good Evening"
    else:
        greeting = "Good Night"

    first_name = _oled_safe_text(
        (elder["display_name"] or elder["full_name"] or "Elder").split()[0],
        max_len=12,
        fallback="Elder",
    )
    line1 = f"{greeting}, {first_name}"
    if len(line1) > 21:
        line1 = line1[:21].rstrip(" ,")

    now_hhmm = now_ist.strftime("%H:%M")
    all_meds = conn.execute(
        """
        SELECT medication_name, scheduled_time, scheduled_time_label, last_taken_status
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
        ORDER BY scheduled_time ASC, id ASC
        """,
        (elderly_id,),
    ).fetchall()

    if not all_meds:
        line2 = "No meds scheduled"
    else:
        unconfirmed = [m for m in all_meds if m["last_taken_status"] == "unconfirmed"]
        upcoming = [m for m in unconfirmed if str(m["scheduled_time"] or "") >= now_hhmm]
        if upcoming:
            nxt = upcoming[0]
            short_med = _oled_safe_text(nxt["medication_name"], max_len=15, fallback="Medicine")
            time_lbl = _oled_safe_text(nxt["scheduled_time_label"] or nxt["scheduled_time"], max_len=10)
            line2 = f"Next: {short_med}\n@ {time_lbl}"
        elif not unconfirmed:
            line2 = "All meds done today!"
        else:
            # Earlier unconfirmed dose still open today — stay honest rather than claiming done
            nxt = unconfirmed[0]
            short_med = _oled_safe_text(nxt["medication_name"], max_len=15, fallback="Medicine")
            time_lbl = _oled_safe_text(nxt["scheduled_time_label"] or nxt["scheduled_time"], max_len=10)
            line2 = f"Next: {short_med}\n@ {time_lbl}"

    return (
        jsonify(
            {
                "ok": True,
                "mode": "idle",
                "buzzer": False,
                "led": "off",
                "line1": line1,
                "line2": line2,
                **sync_fields,
            }
        ),
        200,
    )
