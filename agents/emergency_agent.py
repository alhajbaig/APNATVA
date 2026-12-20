"""Agent 6 (100% DETERMINISTIC — ZERO LLM) — Emergency Response Agent.

Strict atomic SQLite state machine:
    active -> acknowledged -> resolved

Design guarantees:
- ZERO LLM / Groq imports anywhere in this module.
- 60-second deduplication guard inside trigger_sos() prevents duplicate spam rows.
- Every state change verifies caregiver ownership strictly against SQLite.
- Honest error reporting: never claims success when a DB write fails.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from services.auth_helpers import caregiver_owns_elder, get_caregiver_row_for_user

EMERGENCY_AGENT_NAME = "Emergency Response Agent"
DEDUP_WINDOW_SECONDS = 60

VALID_SOURCES: dict[str, str] = {
    "sos_button": "sos_button",
    "web_ui": "sos_button",
    "voice": "sos_button",
    "sensor": "fall_detected",
    "fall_detected": "fall_detected",
    "manual": "manual",
}
VALID_SEVERITIES = frozenset({"low", "medium", "high", "critical"})

EMERGENCY_KEYWORDS: tuple[str, ...] = (
    "chest pain", "can't breathe", "cannot breathe", "breathing trouble",
    "heart attack", "stroke", "fainted", "fell down", "severe bleeding",
    "sos", "help me", "bachao", "chakkar aa raha", "chakkar", "chakar",
    "chakar aa raha", "saans nahi", "seene mein dard", "gir gayi", "gir gaya",
    "गिर गई", "गिर गया", "सांस नहीं", "सीने में दर्द", "चक्कर", "बचाओ",
)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def is_emergency_utterance(text: str) -> bool:
    """Deterministic keyword check for possible medical emergencies."""
    low = (text or "").lower().strip()
    return any(keyword in low for keyword in EMERGENCY_KEYWORDS)


def _source_label(source: str | None) -> str:
    s = (source or "web_ui").strip().lower()
    return {
        "sos_button": "SOS Button",
        "web_ui": "SOS Button",
        "voice": "Voice Assistant",
        "sensor": "Sensor",
        "fall_detected": "Fall Sensor",
        "manual": "Manual",
    }.get(s, s.replace("_", " ").title())


def _enrich_alert_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["source_label"] = _source_label(d.get("source"))
    return d


def _fetch_enriched_alert(conn: sqlite3.Connection, alert_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT
            ea.id,
            ea.elderly_id,
            ea.alert_type,
            COALESCE(ea.source, 'web_ui') AS source,
            ea.severity,
            ea.message,
            ea.status,
            ea.acknowledged_by,
            ea.acknowledged_at,
            ea.resolved_by_caregiver_id,
            ea.triggered_at,
            ea.resolved_at,
            ea.resolution_notes,
            eu.full_name AS elder_name,
            ep.display_name AS elder_display_name,
            eu.login_code AS elder_login_code,
            eu.language_pref AS elder_language_pref,
            ep.age AS elder_age,
            ep.blood_group AS elder_blood_group,
            ep.emergency_contact_phone AS emergency_contact,
            ep.medical_conditions AS medical_notes,
            ep.allergies AS elder_allergies,
            ack_u.full_name AS acknowledged_by_name,
            cg_u.full_name AS caregiver_name,
            cg_u.phone AS caregiver_phone,
            cg_u.id AS caregiver_user_id
        FROM emergency_alerts ea
        JOIN elderly_profiles ep ON ep.id = ea.elderly_id
        JOIN users eu ON eu.id = ep.user_id
        LEFT JOIN users ack_u ON ack_u.id = ea.acknowledged_by
        LEFT JOIN caregivers c ON c.elderly_id = ep.id AND c.is_primary = 1
        LEFT JOIN users cg_u ON cg_u.id = COALESCE(c.user_id, ep.primary_caregiver_id)
        WHERE ea.id = ?
        LIMIT 1
        """,
        (alert_id,),
    ).fetchone()
    return _enrich_alert_row(row)


def trigger_sos(
    conn: sqlite3.Connection,
    elderly_id: int,
    *,
    source: str = "web_ui",
    message: str = "Emergency help requested",
    severity: str = "critical",
) -> dict[str, Any]:
    """Atomically create an active SOS alert (with 60s deduplication guard)."""
    clean_source = (source or "web_ui").strip().lower()
    alert_type = VALID_SOURCES.get(clean_source, "sos_button")
    clean_severity = severity if severity in VALID_SEVERITIES else "critical"
    clean_msg = (message or "Emergency help requested").strip()[:280] or "Emergency help requested"

    # Lookup elder & primary caregiver from SQLite
    meta = conn.execute(
        """
        SELECT
            ep.id AS elderly_id,
            ep.display_name,
            eu.full_name AS elder_name,
            eu.login_code,
            cg_u.id AS caregiver_user_id,
            cg_u.full_name AS caregiver_name,
            cg_u.phone AS caregiver_phone
        FROM elderly_profiles ep
        JOIN users eu ON eu.id = ep.user_id
        LEFT JOIN caregivers c ON c.elderly_id = ep.id AND c.is_primary = 1
        LEFT JOIN users cg_u ON cg_u.id = COALESCE(c.user_id, ep.primary_caregiver_id)
        WHERE ep.id = ?
        LIMIT 1
        """,
        (int(elderly_id),),
    ).fetchone()

    if meta is None:
        return {"ok": False, "status_code": 404, "error": "Elderly profile not found."}

    now_dt = datetime.now()
    now_str = now_dt.isoformat(timespec="seconds")
    cutoff_str = (now_dt - timedelta(seconds=DEDUP_WINDOW_SECONDS)).isoformat(timespec="seconds")

    try:
        conn.execute("BEGIN IMMEDIATE")

        # 60-second deduplication guard inside atomic transaction
        existing = conn.execute(
            """
            SELECT id FROM emergency_alerts
            WHERE elderly_id = ?
              AND status IN ('active', 'acknowledged')
              AND triggered_at >= ?
            ORDER BY triggered_at DESC, id DESC
            LIMIT 1
            """,
            (int(elderly_id), cutoff_str),
        ).fetchone()

        if existing is not None:
            conn.commit()
            alert = _fetch_enriched_alert(conn, int(existing["id"]))
            return {"ok": True, "deduplicated": True, "alert": alert}

        cur = conn.execute(
            """
            INSERT INTO emergency_alerts (
                elderly_id, alert_type, source, severity, message,
                status, triggered_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)
            """,
            (
                int(elderly_id),
                alert_type,
                clean_source,
                clean_severity,
                clean_msg,
                now_str,
                now_str,
                now_str,
            ),
        )
        alert_id = int(cur.lastrowid)

        elder_label = meta["elder_name"] or meta["display_name"]
        source_lbl = _source_label(clean_source)
        if meta["caregiver_user_id"]:
            conn.execute(
                """
                INSERT INTO notifications (
                    recipient_user_id, elderly_id, notification_type, title,
                    message, channel, priority, is_read, status,
                    related_table, related_record_id, created_at
                )
                VALUES (?, ?, 'emergency', ?, ?, ?, 'urgent', 0, 'sent', 'emergency_alerts', ?, ?)
                """,
                (
                    int(meta["caregiver_user_id"]),
                    int(elderly_id),
                    f"SOS — {elder_label}",
                    f"{elder_label} triggered an emergency alert via {source_lbl}: {clean_msg}",
                    "voice" if clean_source == "voice" else "in_app",
                    alert_id,
                    now_str,
                ),
            )

        conn.execute(
            """
            INSERT INTO agent_activity_logs (
                elderly_id, agent_name, action_type, summary,
                related_table, related_record_id, metadata_json, status, created_at
            )
            VALUES (?, ?, 'sos_triggered', ?, 'emergency_alerts', ?, ?, 'escalated', ?)
            """,
            (
                int(elderly_id),
                EMERGENCY_AGENT_NAME,
                f"[{meta['display_name']}] SOS triggered via {source_lbl}: {clean_msg}",
                alert_id,
                json.dumps(
                    {
                        "source": clean_source,
                        "severity": clean_severity,
                        "requires_approval": 1,
                        "elder_name": elder_label,
                    }
                ),
                now_str,
            ),
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "status_code": 500, "error": f"Database error saving SOS alert: {exc}"}

    alert = _fetch_enriched_alert(conn, alert_id)
    return {"ok": True, "deduplicated": False, "alert": alert}


def acknowledge_alert(
    conn: sqlite3.Connection,
    alert_id: int,
    caregiver_user_id: int,
) -> dict[str, Any]:
    """Transition active -> acknowledged (idempotent if already acknowledged)."""
    row = conn.execute(
        "SELECT id, elderly_id, status FROM emergency_alerts WHERE id = ?",
        (int(alert_id),),
    ).fetchone()
    if row is None:
        return {"ok": False, "status_code": 404, "error": "Emergency alert not found."}

    elderly_id = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, int(caregiver_user_id), elderly_id):
        return {"ok": False, "status_code": 403, "error": "You are not authorized for this alert."}

    current_status = str(row["status"])
    if current_status == "resolved":
        return {"ok": False, "status_code": 409, "error": "This alert is already resolved."}
    if current_status == "acknowledged":
        return {"ok": True, "idempotent": True, "alert": _fetch_enriched_alert(conn, int(alert_id))}

    now_str = _now_iso()
    try:
        conn.execute("BEGIN")
        conn.execute(
            """
            UPDATE emergency_alerts
            SET status = 'acknowledged', acknowledged_by = ?, acknowledged_at = ?, updated_at = ?
            WHERE id = ? AND status = 'active'
            """,
            (int(caregiver_user_id), now_str, now_str, int(alert_id)),
        )
        conn.execute(
            """
            UPDATE notifications
            SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?)
            WHERE related_table = 'emergency_alerts' AND related_record_id = ?
            """,
            (now_str, int(alert_id)),
        )
        conn.execute(
            """
            INSERT INTO agent_activity_logs (
                elderly_id, agent_name, action_type, summary,
                related_table, related_record_id, metadata_json, status, created_at
            )
            VALUES (?, ?, 'sos_acknowledged', ?, 'emergency_alerts', ?, ?, 'completed', ?)
            """,
            (
                elderly_id,
                EMERGENCY_AGENT_NAME,
                f"Caregiver acknowledged SOS alert #{alert_id} and is responding.",
                int(alert_id),
                json.dumps({"acknowledged_by": int(caregiver_user_id), "requires_approval": 0}),
                now_str,
            ),
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "status_code": 500, "error": f"Database error acknowledging alert: {exc}"}

    return {"ok": True, "idempotent": False, "alert": _fetch_enriched_alert(conn, int(alert_id))}


def resolve_alert(
    conn: sqlite3.Connection,
    alert_id: int,
    caregiver_user_id: int,
    *,
    note: str | None = None,
) -> dict[str, Any]:
    """Transition active or acknowledged -> resolved with optional resolution note."""
    row = conn.execute(
        "SELECT id, elderly_id, status, acknowledged_by, resolution_notes FROM emergency_alerts WHERE id = ?",
        (int(alert_id),),
    ).fetchone()
    if row is None:
        return {"ok": False, "status_code": 404, "error": "Emergency alert not found."}

    elderly_id = int(row["elderly_id"])
    if not caregiver_owns_elder(conn, int(caregiver_user_id), elderly_id):
        return {"ok": False, "status_code": 403, "error": "You are not authorized for this alert."}

    if str(row["status"]) == "resolved":
        return {"ok": True, "idempotent": True, "alert": _fetch_enriched_alert(conn, int(alert_id))}

    cg_row = get_caregiver_row_for_user(conn, int(caregiver_user_id), elderly_id)
    cg_record_id = int(cg_row["id"]) if cg_row else None
    clean_note = (note or "").strip()[:300] or None
    prev_note = (row["resolution_notes"] or "").strip()
    merged_note = f"{prev_note} | {clean_note}".strip(" |") if (prev_note and clean_note) else (clean_note or prev_note or None)

    now_str = _now_iso()
    ack_by = row["acknowledged_by"] if row["acknowledged_by"] is not None else int(caregiver_user_id)

    try:
        conn.execute("BEGIN")
        conn.execute(
            """
            UPDATE emergency_alerts
            SET status = 'resolved',
                acknowledged_by = ?,
                acknowledged_at = COALESCE(acknowledged_at, ?),
                resolved_by_caregiver_id = ?,
                resolved_at = ?,
                resolution_notes = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (ack_by, now_str, cg_record_id, now_str, merged_note, now_str, int(alert_id)),
        )
        conn.execute(
            """
            UPDATE notifications
            SET is_read = 1, status = 'read', read_at = COALESCE(read_at, ?)
            WHERE related_table = 'emergency_alerts' AND related_record_id = ?
            """,
            (now_str, int(alert_id)),
        )
        conn.execute(
            """
            INSERT INTO agent_activity_logs (
                elderly_id, agent_name, action_type, summary,
                related_table, related_record_id, metadata_json, status, created_at
            )
            VALUES (?, ?, 'sos_resolved', ?, 'emergency_alerts', ?, ?, 'completed', ?)
            """,
            (
                elderly_id,
                EMERGENCY_AGENT_NAME,
                f"SOS alert #{alert_id} marked resolved." + (f" Note: {clean_note}" if clean_note else ""),
                int(alert_id),
                json.dumps({"resolved_by": int(caregiver_user_id), "note": clean_note, "requires_approval": 0}),
                now_str,
            ),
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"ok": False, "status_code": 500, "error": f"Database error resolving alert: {exc}"}

    return {"ok": True, "idempotent": False, "alert": _fetch_enriched_alert(conn, int(alert_id))}


def get_active_alerts_for_caregiver(conn: sqlite3.Connection, caregiver_user_id: int) -> list[dict[str, Any]]:
    """Return ALL active and acknowledged alerts across every elder linked to this caregiver."""
    rows = conn.execute(
        """
        SELECT
            ea.id,
            ea.elderly_id,
            ea.alert_type,
            COALESCE(ea.source, 'web_ui') AS source,
            ea.severity,
            ea.message,
            ea.status,
            ea.acknowledged_by,
            ea.acknowledged_at,
            ea.triggered_at,
            ea.resolved_at,
            ea.resolution_notes,
            eu.full_name AS elder_name,
            ep.display_name AS elder_display_name,
            eu.login_code AS elder_login_code,
            eu.language_pref AS elder_language_pref,
            ep.age AS elder_age,
            ep.blood_group AS elder_blood_group,
            ep.emergency_contact_phone AS emergency_contact,
            ep.medical_conditions AS medical_notes,
            ep.allergies AS elder_allergies,
            ack_u.full_name AS acknowledged_by_name
        FROM emergency_alerts ea
        JOIN elderly_profiles ep ON ep.id = ea.elderly_id
        JOIN users eu ON eu.id = ep.user_id
        LEFT JOIN users ack_u ON ack_u.id = ea.acknowledged_by
        WHERE ea.status IN ('active', 'acknowledged')
          AND (
              ep.primary_caregiver_id = ?
              OR EXISTS (
                  SELECT 1 FROM caregivers c
                  JOIN elder_caregivers ec ON ec.caregiver_id = c.id AND ec.elderly_id = ep.id
                  WHERE c.elderly_id = ep.id AND c.user_id = ? AND ec.status = 'approved'
              )
          )
        ORDER BY
            CASE ea.status WHEN 'active' THEN 0 ELSE 1 END ASC,
            ea.triggered_at ASC,
            ea.id ASC
        """,
        (int(caregiver_user_id), int(caregiver_user_id)),
    ).fetchall()
    return [_enrich_alert_row(r) for r in rows if r is not None]


def get_alert_status_for_elder(conn: sqlite3.Connection, elderly_id: int) -> dict[str, Any]:
    """Return elder's latest active/acknowledged alert + linked primary caregiver contact."""
    cg = conn.execute(
        """
        SELECT u.id AS user_id, u.full_name, u.phone, COALESCE(c.relationship, 'Caregiver') AS relationship
        FROM elderly_profiles ep
        LEFT JOIN caregivers c ON c.elderly_id = ep.id AND c.is_primary = 1
        LEFT JOIN users u ON u.id = COALESCE(c.user_id, ep.primary_caregiver_id)
        WHERE ep.id = ?
        LIMIT 1
        """,
        (int(elderly_id),),
    ).fetchone()

    active_row = conn.execute(
        """
        SELECT id FROM emergency_alerts
        WHERE elderly_id = ? AND status IN ('active', 'acknowledged')
        ORDER BY triggered_at DESC, id DESC
        LIMIT 1
        """,
        (int(elderly_id),),
    ).fetchone()

    alert = _fetch_enriched_alert(conn, int(active_row["id"])) if active_row else None
    return {
        "alert": alert,
        "caregiver": {
            "user_id": int(cg["user_id"]) if cg and cg["user_id"] else None,
            "name": cg["full_name"] if cg and cg["full_name"] else None,
            "phone": cg["phone"] if cg and cg["phone"] else None,
            "relationship": cg["relationship"] if cg else "Caregiver",
        },
    }


def get_alert_history_for_caregiver(
    conn: sqlite3.Connection, caregiver_user_id: int, limit: int = 50
) -> list[dict[str, Any]]:
    """Return chronological alert history across all elders linked to this caregiver."""
    safe_limit = max(1, min(100, int(limit)))
    rows = conn.execute(
        """
        SELECT
            ea.id,
            ea.elderly_id,
            ea.alert_type,
            COALESCE(ea.source, 'web_ui') AS source,
            ea.severity,
            ea.message,
            ea.status,
            ea.acknowledged_by,
            ea.acknowledged_at,
            ea.triggered_at,
            ea.resolved_at,
            ea.resolution_notes,
            eu.full_name AS elder_name,
            ep.display_name AS elder_display_name,
            eu.login_code AS elder_login_code,
            ack_u.full_name AS acknowledged_by_name
        FROM emergency_alerts ea
        JOIN elderly_profiles ep ON ep.id = ea.elderly_id
        JOIN users eu ON eu.id = ep.user_id
        LEFT JOIN users ack_u ON ack_u.id = ea.acknowledged_by
        WHERE ep.primary_caregiver_id = ?
           OR EXISTS (
               SELECT 1 FROM caregivers c
               JOIN elder_caregivers ec ON ec.caregiver_id = c.id AND ec.elderly_id = ep.id
               WHERE c.elderly_id = ep.id AND c.user_id = ? AND ec.status = 'approved'
           )
        ORDER BY ea.triggered_at DESC, ea.id DESC
        LIMIT ?
        """,
        (int(caregiver_user_id), int(caregiver_user_id), safe_limit),
    ).fetchall()
    return [_enrich_alert_row(r) for r in rows if r is not None]


def trigger_emergency_hint(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    caregiver_user_id: int | None,
    elder_display: str,
    friendly_name: str,
    caregiver_first: str,
    language_pref: str,
    raw_text: str,
) -> dict[str, Any]:
    """Voice Companion bridge: fires the real deterministic SOS alert into emergency_alerts."""
    del caregiver_user_id, elder_display
    sos_res = trigger_sos(
        conn,
        elderly_id,
        source="voice",
        message=raw_text or "Urgent help requested via voice assistant",
        severity="critical",
    )
    saved = bool(sos_res.get("ok"))

    if saved:
        reply = {
            "english": f"{friendly_name}, please sit down safely and call {caregiver_first} right away. I have sent an emergency alert.",
            "hindi": f"{friendly_name}, कृपया आराम से बैठ जाइए और तुरंत {caregiver_first} को कॉल कीजिए। मैंने आपातकालीन अलर्ट भेज दिया है।",
            "hinglish": f"{friendly_name}, please aaram se baith jaiye aur turant {caregiver_first} ko call kijiye. Maine emergency alert bhej diya hai.",
        }.get(language_pref, f"{friendly_name}, please call {caregiver_first} right away.")
        action = {"type": "sos_triggered", "label": "Emergency alert sent"}
    else:
        reply = {
            "english": f"{friendly_name}, I could not send the alert right now. Please call {caregiver_first} directly.",
            "hindi": f"{friendly_name}, अभी अलर्ट नहीं जा सका। कृपया तुरंत {caregiver_first} को सीधे कॉल कीजिए।",
            "hinglish": f"{friendly_name}, abhi alert save nahi ho saka. Please {caregiver_first} ko seedha call kijiye.",
        }.get(language_pref, f"{friendly_name}, please call {caregiver_first} directly.")
        action = {"type": "sos_failed", "label": "Alert failed — call caregiver"}

    return {
        "reply": reply,
        "intent": "emergency_hint",
        "action_performed": action,
        "suggested_action": "notify_caregiver",
        "requires_approval": True,
        "alert": sos_res.get("alert"),
        "alert_saved": saved,
    }
