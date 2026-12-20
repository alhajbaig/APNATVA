"""Reusable two-way notification helpers for APNATVA's notifications table."""

from __future__ import annotations

import sqlite3
from datetime import datetime

_NOTIF_TYPE_TO_LEGACY = {
    "task_assigned": "task",
    "draft_approved": "appointment",
    "medicine_added": "medication_reminder",
    "caregiver_note": "system",
    "reminder_missed": "medication_reminder",
    "sos": "emergency",
    "medication_skipped": "medication_skipped",
}


def notify_caregiver(
    conn: sqlite3.Connection,
    *,
    recipient_user_id: int,
    elderly_id: int | None,
    notification_type: str,
    title: str,
    message: str,
    channel: str = "in_app",
    priority: str = "normal",
    related_table: str | None = None,
    related_record_id: int | None = None,
    notif_type: str | None = None,
    created_at: str | None = None,
) -> int:
    """Insert an unread notification row strictly addressed to a caregiver."""
    ts = created_at or datetime.now().isoformat(timespec="seconds")
    semantic = notif_type or notification_type
    cur = conn.execute(
        """
        INSERT INTO notifications (
            recipient_user_id, recipient_role, elderly_id, notification_type, notif_type,
            title, message, channel, priority, is_read, status,
            related_table, related_record_id, created_at
        )
        VALUES (?, 'caregiver', ?, ?, ?, ?, ?, ?, ?, 0, 'sent', ?, ?, ?)
        """,
        (
            recipient_user_id,
            elderly_id,
            notification_type,
            semantic,
            title,
            message,
            channel,
            priority,
            related_table,
            related_record_id,
            ts,
        ),
    )
    return int(cur.lastrowid)


def notify_elder(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    notif_type: str,
    title: str,
    message: str,
    channel: str = "in_app",
    priority: str = "normal",
    related_table: str | None = None,
    related_record_id: int | None = None,
    created_at: str | None = None,
) -> int | None:
    """Insert an unread live notification strictly addressed to an elderly resident.

    Resolves the elder's users.id automatically. Safe to call inside an existing
    SQLite transaction (does not call commit()).
    """
    row = conn.execute(
        "SELECT user_id FROM elderly_profiles WHERE id = ? LIMIT 1",
        (int(elderly_id),),
    ).fetchone()
    if row is None or not row["user_id"]:
        return None

    elder_uid = int(row["user_id"])
    legacy_type = _NOTIF_TYPE_TO_LEGACY.get(notif_type, "system")
    ts = created_at or datetime.now().isoformat(timespec="seconds")
    cur = conn.execute(
        """
        INSERT INTO notifications (
            recipient_user_id, recipient_role, elderly_id, notification_type, notif_type,
            title, message, channel, priority, is_read, status,
            related_table, related_record_id, created_at
        )
        VALUES (?, 'elderly', ?, ?, ?, ?, ?, ?, ?, 0, 'sent', ?, ?, ?)
        """,
        (
            elder_uid,
            int(elderly_id),
            legacy_type,
            str(notif_type or "general"),
            str(title or "Update from your caregiver")[:140],
            str(message or "").strip()[:320],
            channel,
            priority,
            related_table,
            related_record_id,
            ts,
        ),
    )
    return int(cur.lastrowid)


def notify_all_caregivers(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    notification_type: str = "system",
    notif_type: str = "system",
    title: str,
    message: str,
    channel: str = "in_app",
    priority: str = "normal",
    related_table: str | None = None,
    related_record_id: int | None = None,
    created_at: str | None = None,
) -> list[int]:
    """Send an unread caregiver notification to the primary AND all approved co-caregivers."""
    from services.auth_helpers import get_approved_caregiver_user_ids

    uids = get_approved_caregiver_user_ids(conn, elderly_id)
    ids: list[int] = []
    for uid in uids:
        nid = notify_caregiver(
            conn,
            recipient_user_id=uid,
            elderly_id=elderly_id,
            notification_type=notification_type,
            notif_type=notif_type,
            title=title,
            message=message,
            channel=channel,
            priority=priority,
            related_table=related_table,
            related_record_id=related_record_id,
            created_at=created_at,
        )
        ids.append(nid)
    return ids
