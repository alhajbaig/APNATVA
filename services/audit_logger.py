"""Reusable audit logging helper for APNATVA's agent_activity_logs table."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any


def log_agent_action(
    conn: sqlite3.Connection,
    *,
    elderly_id: int | None,
    agent_name: str,
    action_type: str,
    summary: str,
    related_table: str = "medication_schedules",
    related_record_id: int | None = None,
    metadata: dict[str, Any] | None = None,
    status: str = "completed",
    created_at: str | None = None,
) -> int:
    """Insert a structured audit entry into agent_activity_logs."""
    ts = created_at or datetime.now().isoformat(timespec="seconds")
    cur = conn.execute(
        """
        INSERT INTO agent_activity_logs (
            elderly_id, agent_name, action_type, summary,
            related_table, related_record_id, metadata_json, status, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            elderly_id,
            agent_name,
            action_type,
            summary,
            related_table,
            related_record_id,
            json.dumps(metadata or {}),
            status,
            ts,
        ),
    )
    return int(cur.lastrowid)
