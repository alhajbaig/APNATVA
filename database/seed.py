"""Database initializer for APNATVA (clean empty schema — zero dummy data).

Automatic seeding is intentionally disabled so local SQLite storage
(`database/apnatva.db`) contains ONLY real families created through the
Caregiver One-Time Family Setup Wizard (/auth/caregiver/signup).

Usage:
    python database/seed.py
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Config  # noqa: E402
from database.db import get_connection, get_table_row_counts, init_db  # noqa: E402


def ensure_clean_schema(db_path: str | None = None) -> dict[str, int]:
    """Initialize empty SQLite tables (WAL mode + foreign keys) without seeding dummy data."""
    resolved = init_db(db_path or Config.DATABASE_PATH)
    conn = get_connection(resolved)
    try:
        return get_table_row_counts(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    counts = ensure_clean_schema()
    print("APNATVA database initialized cleanly (no demo seed data inserted).")
    print(f"Database path: {Config.DATABASE_PATH}")
    print("Register your real family account at /auth/caregiver/signup.")
    print("-" * 46)
    for tbl, cnt in counts.items():
        print(f"  {tbl:<24} {cnt:>4} row(s)")
    print("-" * 46)
    print(f"  {'TOTAL':<24} {sum(counts.values()):>4} row(s)")
