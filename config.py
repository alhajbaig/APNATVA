"""Application configuration loader for APNATVA (Phase 1 + Phase 2)."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_db_path(raw_path: str | None) -> str:
    candidate = Path(raw_path or "database/apnatva.db")
    if not candidate.is_absolute():
        candidate = BASE_DIR / candidate
    return str(candidate.resolve())


class Config:
    """Central Flask configuration."""

    APP_NAME = "APNATVA"
    SECRET_KEY = os.getenv("SECRET_KEY", "apnatva-phase1-dev-secret-change-in-prod")
    DATABASE_PATH = _resolve_db_path(os.getenv("DATABASE_PATH"))
    DEBUG = _parse_bool(os.getenv("FLASK_DEBUG"), default=True)
    PORT = int(os.getenv("PORT", "5000"))

    # Secure session cookies
    SESSION_COOKIE_NAME = "apnatva_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _parse_bool(os.getenv("SESSION_COOKIE_SECURE"), default=False)
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)

    # Phase 2: Groq API (Server-side only — never exposed to frontend)
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
    GROQ_CHAT_MODEL = os.getenv("GROQ_CHAT_MODEL", "openai/gpt-oss-20b").strip()
    GROQ_STT_MODEL = os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo").strip()

    JSON_SORT_KEYS = False
