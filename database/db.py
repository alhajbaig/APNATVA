"""SQLite database connection helpers, schema initialization, and safe migrations."""

from __future__ import annotations

import secrets
import sqlite3
from pathlib import Path
from typing import Dict

from flask import Flask, current_app, g

from config import Config

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

TABLE_NAMES: tuple[str, ...] = (
    "users",
    "elderly_profiles",
    "caregivers",
    "tasks",
    "medication_schedules",
    "appointments",
    "emergency_alerts",
    "sensor_readings",
    "caregiver_handovers",
    "agent_activity_logs",
    "notifications",
    "reminder_events",
    "elder_caregivers",
    "daily_reports",
)


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Open a configured SQLite connection with foreign keys enforced."""
    target = Path(db_path or Config.DATABASE_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(target), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def get_db() -> sqlite3.Connection:
    """Return a request-scoped SQLite connection for Flask routes."""
    if "db" not in g:
        db_path = current_app.config.get("DATABASE_PATH", Config.DATABASE_PATH)
        g.db = get_connection(db_path)
    return g.db


def close_db(error: BaseException | None = None) -> None:
    """Close the request-scoped SQLite connection if open."""
    del error
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(str(row["name"]).lower() == column.lower() for row in rows)


def _generate_unique_login_code_in_conn(conn: sqlite3.Connection) -> str:
    for _ in range(100):
        code = f"APN-{1000 + secrets.randbelow(9000)}"
        exists = conn.execute(
            "SELECT 1 FROM users WHERE LOWER(login_code) = LOWER(?)", (code,)
        ).fetchone()
        if not exists:
            return code
    raise RuntimeError("Could not generate a unique APN login code.")


def _apply_safe_migrations(conn: sqlite3.Connection) -> None:
    """Non-destructively upgrade existing SQLite DBs for multi-elder support."""
    # 1. Add users.login_code if missing
    if not _column_exists(conn, "users", "login_code"):
        conn.execute("ALTER TABLE users ADD COLUMN login_code TEXT")

    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_login_code ON users (login_code)"
    )

    # 2. Add elderly_profiles.primary_caregiver_id if missing
    if not _column_exists(conn, "elderly_profiles", "primary_caregiver_id"):
        conn.execute("ALTER TABLE elderly_profiles ADD COLUMN primary_caregiver_id INTEGER")

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_elderly_primary_cg ON elderly_profiles (primary_caregiver_id)"
    )

    # 3. Backfill login_code for existing elderly users that lack one
    elder_users = conn.execute(
        "SELECT id, email FROM users WHERE role = 'elderly' AND (login_code IS NULL OR login_code = '') ORDER BY id ASC"
    ).fetchall()
    for row in elder_users:
        code = _generate_unique_login_code_in_conn(conn)
        conn.execute(
            "UPDATE users SET login_code = ? WHERE id = ?", (code, int(row["id"]))
        )

    # 4. Backfill elderly_profiles.primary_caregiver_id from caregivers table
    unlinked = conn.execute(
        "SELECT id FROM elderly_profiles WHERE primary_caregiver_id IS NULL"
    ).fetchall()
    for ep in unlinked:
        cg = conn.execute(
            """
            SELECT user_id FROM caregivers
            WHERE elderly_id = ?
            ORDER BY is_primary DESC, id ASC
            LIMIT 1
            """,
            (int(ep["id"]),),
        ).fetchone()
        if cg:
            conn.execute(
                "UPDATE elderly_profiles SET primary_caregiver_id = ? WHERE id = ?",
                (int(cg["user_id"]), int(ep["id"])),
            )

    # 5. Ensure tasks and appointments CHECK constraints allow 'draft' status
    _upgrade_draft_check_constraints(conn)

    # 6. Phase 4 additive columns on emergency_alerts (safe & non-destructive)
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='emergency_alerts'"
    ).fetchone():
        if not _column_exists(conn, "emergency_alerts", "source"):
            conn.execute("ALTER TABLE emergency_alerts ADD COLUMN source TEXT NOT NULL DEFAULT 'web_ui'")
        if not _column_exists(conn, "emergency_alerts", "acknowledged_by"):
            conn.execute("ALTER TABLE emergency_alerts ADD COLUMN acknowledged_by INTEGER")
        if not _column_exists(conn, "emergency_alerts", "acknowledged_at"):
            conn.execute("ALTER TABLE emergency_alerts ADD COLUMN acknowledged_at TEXT")

    # 7. Phase 5 additive columns on elderly_profiles (per-elder reminder intervals)
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='elderly_profiles'"
    ).fetchone():
        if not _column_exists(conn, "elderly_profiles", "nudge_delay_mins"):
            conn.execute("ALTER TABLE elderly_profiles ADD COLUMN nudge_delay_mins INTEGER NOT NULL DEFAULT 5")
        if not _column_exists(conn, "elderly_profiles", "escalate_delay_mins"):
            conn.execute("ALTER TABLE elderly_profiles ADD COLUMN escalate_delay_mins INTEGER NOT NULL DEFAULT 10")

    # 8. Phase 5 reminder_events table (safe & idempotent for existing DBs)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reminder_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            elderly_id INTEGER NOT NULL REFERENCES elderly_profiles(id) ON DELETE CASCADE,
            item_type TEXT CHECK(item_type IN ('medicine', 'task')) NOT NULL,
            item_id INTEGER NOT NULL,
            item_title TEXT NOT NULL,
            item_meta TEXT,
            due_date TEXT NOT NULL,
            scheduled_time TEXT NOT NULL,
            stage TEXT CHECK(stage IN ('due_1', 'due_2', 'escalated_caregiver')) DEFAULT 'due_1',
            status TEXT CHECK(status IN ('active', 'snoozed', 'confirmed', 'skipped', 'missed', 'resolved_by_caregiver')) DEFAULT 'active',
            snooze_count INTEGER DEFAULT 0,
            snooze_until TEXT,
            last_notified_at TEXT,
            escalated_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(item_type, item_id, due_date)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reminders_elderly_status ON reminder_events (elderly_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reminders_due_date ON reminder_events (due_date, status)")

    # 9. Two-Way Live Notifications additive columns on notifications table
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notifications'"
    ).fetchone():
        if not _column_exists(conn, "notifications", "recipient_role"):
            conn.execute("ALTER TABLE notifications ADD COLUMN recipient_role TEXT NOT NULL DEFAULT 'caregiver'")
        if not _column_exists(conn, "notifications", "notif_type"):
            conn.execute("ALTER TABLE notifications ADD COLUMN notif_type TEXT NOT NULL DEFAULT 'general'")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_notifications_elder_role ON notifications (elderly_id, recipient_role, is_read, created_at DESC)"
    )

    # 10. Phase 6: elder_caregivers (approval-gated co-caregiver access) + daily_reports
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS elder_caregivers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            elderly_id INTEGER NOT NULL REFERENCES elderly_profiles(id) ON DELETE CASCADE,
            caregiver_id INTEGER NOT NULL REFERENCES caregivers(id) ON DELETE CASCADE,
            role TEXT CHECK(role IN ('primary', 'co_caregiver')) NOT NULL DEFAULT 'co_caregiver',
            status TEXT CHECK(status IN ('pending', 'approved', 'declined', 'removed')) NOT NULL DEFAULT 'pending',
            requested_at TEXT DEFAULT CURRENT_TIMESTAMP,
            responded_at TEXT,
            responded_by INTEGER REFERENCES users(id),
            UNIQUE(elderly_id, caregiver_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS daily_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            elderly_id INTEGER NOT NULL REFERENCES elderly_profiles(id) ON DELETE CASCADE,
            report_date TEXT NOT NULL,
            summary_text TEXT NOT NULL,
            stats_json TEXT NOT NULL,
            model_used TEXT NOT NULL DEFAULT 'deterministic_fallback',
            generated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(elderly_id, report_date)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_elder_cg_status ON elder_caregivers (elderly_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_daily_reports_elder_date ON daily_reports (elderly_id, report_date DESC)")

    # Safe additive Smart Pill Refill columns on medication_schedules
    for col_name, col_def in (
        ("stock_count", "INTEGER"),
        ("low_stock_threshold", "INTEGER DEFAULT 3"),
        ("refill_alerted", "INTEGER DEFAULT 0"),
        ("last_refill_at", "TEXT"),
    ):
        if not _column_exists(conn, "medication_schedules", col_name):
            try:
                conn.execute(f"ALTER TABLE medication_schedules ADD COLUMN {col_name} {col_def}")
            except sqlite3.OperationalError:
                pass

    # Backfill existing caregivers rows into elder_caregivers as approved primary/co_caregiver
    conn.execute(
        """
        INSERT OR IGNORE INTO elder_caregivers (elderly_id, caregiver_id, role, status, requested_at, responded_at)
        SELECT
            c.elderly_id,
            c.id,
            CASE WHEN c.is_primary = 1 THEN 'primary' ELSE 'co_caregiver' END,
            'approved',
            COALESCE(c.created_at, datetime('now', 'localtime')),
            COALESCE(c.created_at, datetime('now', 'localtime'))
        FROM caregivers c
        """
    )


def _upgrade_draft_check_constraints(conn: sqlite3.Connection) -> None:
    """Safely rebuild tasks / appointments if their CHECK constraint lacks 'draft'."""
    tasks_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='tasks'"
    ).fetchone()
    if tasks_sql_row and "'draft'" not in (tasks_sql_row["sql"] or ""):
        conn.execute("PRAGMA foreign_keys = OFF;")
        try:
            conn.execute("BEGIN")
            conn.execute(
                """
                CREATE TABLE tasks_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    elderly_id INTEGER NOT NULL,
                    assigned_caregiver_id INTEGER,
                    title TEXT NOT NULL,
                    description TEXT,
                    category TEXT NOT NULL DEFAULT 'general',
                    priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
                    due_at TEXT,
                    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('draft', 'pending', 'in_progress', 'completed', 'cancelled')),
                    completed_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE,
                    FOREIGN KEY (assigned_caregiver_id) REFERENCES caregivers (id) ON DELETE SET NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO tasks_new (
                    id, elderly_id, assigned_caregiver_id, title, description,
                    category, priority, due_at, status, completed_at, created_at, updated_at
                )
                SELECT id, elderly_id, assigned_caregiver_id, title, description,
                       category, priority, due_at, status, completed_at, created_at, updated_at
                FROM tasks
                """
            )
            conn.execute("DROP TABLE tasks")
            conn.execute("ALTER TABLE tasks_new RENAME TO tasks")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_elderly_status ON tasks (elderly_id, status)")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON;")

    appt_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='appointments'"
    ).fetchone()
    if appt_sql_row and "'draft'" not in (appt_sql_row["sql"] or ""):
        conn.execute("PRAGMA foreign_keys = OFF;")
        try:
            conn.execute("BEGIN")
            conn.execute(
                """
                CREATE TABLE appointments_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    elderly_id INTEGER NOT NULL,
                    caregiver_id INTEGER,
                    doctor_name TEXT NOT NULL,
                    specialty TEXT NOT NULL,
                    clinic_name TEXT,
                    appointment_at TEXT NOT NULL,
                    notes TEXT,
                    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('draft', 'scheduled', 'confirmed', 'completed', 'cancelled', 'rescheduled')),
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE,
                    FOREIGN KEY (caregiver_id) REFERENCES caregivers (id) ON DELETE SET NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO appointments_new (
                    id, elderly_id, caregiver_id, doctor_name, specialty,
                    clinic_name, appointment_at, notes, status, created_at, updated_at
                )
                SELECT id, elderly_id, caregiver_id, doctor_name, specialty,
                       clinic_name, appointment_at, notes, status, created_at, updated_at
                FROM appointments
                """
            )
            conn.execute("DROP TABLE appointments")
            conn.execute("ALTER TABLE appointments_new RENAME TO appointments")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_appointments_elderly_at ON appointments (elderly_id, appointment_at)")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON;")


def init_db(db_path: str | None = None) -> str:
    """Create database tables if missing and apply safe additive migrations."""
    resolved = str(Path(db_path or Config.DATABASE_PATH).resolve())
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")

    conn = get_connection(resolved)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        # Check if users table already exists (so schema.sql index on login_code doesn't fail pre-migration)
        has_users = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        if has_users:
            _apply_safe_migrations(conn)
        conn.executescript(schema_sql)
        _apply_safe_migrations(conn)
        conn.commit()
    finally:
        conn.close()

    return resolved


def get_table_row_counts(conn: sqlite3.Connection) -> Dict[str, int]:
    """Return row counts for all 11 tables in the static allowlist."""
    counts: Dict[str, int] = {}
    for table in TABLE_NAMES:
        row = conn.execute(f"SELECT COUNT(*) AS count FROM {table}").fetchone()
        counts[table] = int(row["count"]) if row else 0
    return counts


def init_app(app: Flask) -> None:
    """Register database teardown hooks with the Flask application."""
    app.teardown_appcontext(close_db)
