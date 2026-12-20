"""Isolated, non-blocking Live Voice Mood & Stress Detection blueprint.

Additive only: creates `mood_logs` via `CREATE TABLE IF NOT EXISTS` without
altering or dropping any existing APNATVA table.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import joblib
import numpy as np
from flask import Blueprint, jsonify, request

from database.db import get_db
from services.auth_helpers import (
    get_authorized_elder_id,
    login_required,
    role_required,
)
from services.ser_features import SAMPLE_RATE, extract_features, load_and_normalize_audio

mood_detection_bp = Blueprint("mood_detection", __name__)

BASE_DIR = Path(__file__).resolve().parent.parent
MODELS_DIR = BASE_DIR / "models"
CNN_MODEL_PATH = MODELS_DIR / "apnatva_ser_1dcnn.keras"
MLP_MODEL_PATH = MODELS_DIR / "apnatva_ser_mlp.pkl"
SCALER_PATH = MODELS_DIR / "ser_scaler.pkl"
LABELS_PATH = MODELS_DIR / "ser_labels.json"

IST = ZoneInfo("Asia/Kolkata")
ALLOWED_AUDIO_EXTS = {".webm", ".ogg", ".wav", ".mp3", ".m4a", ".mp4"}
NEGATIVE_EMOTIONS = {"sad_lonely", "anxious_fear", "stressed_angry"}

HIGH_RISK_KEYWORDS: tuple[str, ...] = (
    "chest pain",
    "breathless",
    "gir gaya",
    "gir gayi",
    "chakkar",
    "saans",
    "seene",
    "behosh",
    "dizzy",
    "dard",
)

MEDIUM_RISK_KEYWORDS: tuple[str, ...] = (
    "dard ho raha",
    "neend nahi",
    "ghabrahat",
    "tension",
    "anxious",
    "lonely",
    "thakan",
    "akela",
    "udaas",
    "tired",
    "sad",
)

_MODEL_LOCK = threading.Lock()
_LOADED_STATE: dict[str, Any] = {
    "attempted": False,
    "kind": None,  # "keras" | "sklearn" | None
    "model": None,
    "scaler": None,
    "labels": None,
    "mtime_sig": None,
}


def ensure_mood_table(conn: sqlite3.Connection) -> None:
    """Create `mood_logs` safely if it does not already exist."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mood_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            elder_id INTEGER,
            emotion TEXT,
            confidence REAL,
            risk_level TEXT,
            audio_emotion TEXT,
            text_signal TEXT,
            transcript_snippet TEXT,
            created_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_mood_logs_elder_created
        ON mood_logs(elder_id, created_at)
        """
    )
    conn.commit()


def _artifact_signature() -> tuple[float | None, ...]:
    paths = [CNN_MODEL_PATH, MLP_MODEL_PATH, SCALER_PATH, LABELS_PATH]
    sig: list[float | None] = []
    for p in paths:
        try:
            sig.append(p.stat().st_mtime if p.exists() else None)
        except OSError:
            sig.append(None)
    return tuple(sig)


def _load_model_lazy() -> tuple[bool, str | None]:
    """Thread-safe lazy loader for SER model artifacts (auto-reloads if newly trained)."""
    sig = _artifact_signature()
    if _LOADED_STATE["attempted"] and _LOADED_STATE["mtime_sig"] == sig and _LOADED_STATE["model"] is not None:
        return True, None

    with _MODEL_LOCK:
        sig = _artifact_signature()
        if _LOADED_STATE["attempted"] and _LOADED_STATE["mtime_sig"] == sig and _LOADED_STATE["model"] is not None:
            return True, None

        _LOADED_STATE["attempted"] = True
        _LOADED_STATE["mtime_sig"] = sig

        if not SCALER_PATH.exists() or not LABELS_PATH.exists():
            _LOADED_STATE.update({"kind": None, "model": None, "scaler": None, "labels": None})
            return False, "model_not_trained"

        if not CNN_MODEL_PATH.exists() and not MLP_MODEL_PATH.exists():
            _LOADED_STATE.update({"kind": None, "model": None, "scaler": None, "labels": None})
            return False, "model_not_trained"

        try:
            scaler = joblib.load(SCALER_PATH)
            labels = json.loads(LABELS_PATH.read_text(encoding="utf-8"))

            if CNN_MODEL_PATH.exists():
                import tensorflow as tf

                model = tf.keras.models.load_model(str(CNN_MODEL_PATH), compile=False)
                _LOADED_STATE.update(
                    {"kind": "keras", "model": model, "scaler": scaler, "labels": list(labels)}
                )
                return True, None

            model = joblib.load(MLP_MODEL_PATH)
            _LOADED_STATE.update(
                {"kind": "sklearn", "model": model, "scaler": scaler, "labels": list(labels)}
            )
            return True, None
        except Exception as exc:
            _LOADED_STATE.update({"kind": None, "model": None, "scaler": None, "labels": None})
            return False, f"model_load_failed: {exc}"


def _predict_audio_emotion(wav_path: str) -> tuple[str, float]:
    """Extract 182-dim features, scale, and predict emotion + confidence."""
    y = load_and_normalize_audio(wav_path)
    feats = extract_features(y, SAMPLE_RATE).reshape(1, -1)

    scaler = _LOADED_STATE["scaler"]
    model = _LOADED_STATE["model"]
    labels = _LOADED_STATE["labels"]
    kind = _LOADED_STATE["kind"]

    feats_scaled = np.nan_to_num(scaler.transform(feats)).astype(np.float32)

    if kind == "keras":
        probs = model.predict(feats_scaled[..., np.newaxis], verbose=0)[0]
    else:
        probs = model.predict_proba(feats_scaled)[0]

    best_idx = int(np.argmax(probs))
    return str(labels[best_idx]), float(probs[best_idx])


def _keyword_matches(text: str, kw: str) -> bool:
    """Match keyword using word boundaries for ASCII terms to prevent substring false hits."""
    if kw.isascii():
        return re.search(rf"\b{re.escape(kw)}\b", text) is not None
    return kw in text


def _detect_text_signal(transcript: str) -> tuple[str | None, str]:
    """Check Hindi/Hinglish/English transcript for curated elderly distress signals.

    Returns (matched_keyword, severity: 'high' | 'medium' | 'none').
    """
    text = (transcript or "").strip().lower()
    if not text:
        return None, "none"

    for kw in HIGH_RISK_KEYWORDS:
        if _keyword_matches(text, kw):
            return kw, "high"

    for kw in MEDIUM_RISK_KEYWORDS:
        if _keyword_matches(text, kw):
            return kw, "medium"

    return None, "none"


def _compute_risk_level(
    audio_emotion: str,
    confidence: float,
    text_severity: str,
) -> str:
    if text_severity == "high" or (
        audio_emotion in {"anxious_fear", "stressed_angry"} and confidence >= 0.72
    ):
        return "high"
    if text_severity == "medium" or (
        audio_emotion in {"sad_lonely", "anxious_fear", "stressed_angry"} and confidence >= 0.50
    ):
        return "medium"
    return "low"


def _convert_to_wav_ffmpeg(input_path: str, output_path: str) -> bool:
    """Safely transcode browser webm/ogg/mp3/m4a to mono 22050Hz WAV via ffmpeg."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return False
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-loglevel",
            "error",
            "-i",
            input_path,
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-f",
            "wav",
            output_path,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=15,
        check=False,
    )
    return proc.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 44


@mood_detection_bp.route("/api/elderly/mood/analyze", methods=["POST"])
@login_required
def analyze_mood():
    """Analyze voice utterance mood + Hinglish/Hindi text risk signals (non-blocking)."""
    ready, reason = _load_model_lazy()
    if not ready:
        return jsonify({"ok": True, "status": "model_not_trained", "reason": reason}), 200

    audio_file = request.files.get("audio")
    if audio_file is None or not audio_file.filename:
        return jsonify({"ok": False, "error": "Missing audio file."}), 400

    transcript = str(request.form.get("transcript", "") or "").strip()
    requested_elder_id = request.form.get("elder_id")

    conn = get_db()
    ensure_mood_table(conn)

    elder_id, err_status, err_msg = get_authorized_elder_id(conn, requested_elder_id)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if elder_id is None:
        return jsonify({"ok": False, "error": "No elder profile associated with this account."}), 404

    orig_ext = Path(audio_file.filename).suffix.lower() or ".webm"
    if orig_ext not in ALLOWED_AUDIO_EXTS:
        orig_ext = ".webm"

    temp_in: str | None = None
    temp_wav: str | None = None
    try:
        fd_in, temp_in = tempfile.mkstemp(prefix="apv_mood_in_", suffix=orig_ext)
        os.close(fd_in)
        audio_file.save(temp_in)

        if os.path.getsize(temp_in) < 100:
            return jsonify({"ok": False, "error": "Audio file is empty."}), 400

        if orig_ext == ".wav":
            wav_to_use = temp_in
        else:
            fd_wav, temp_wav = tempfile.mkstemp(prefix="apv_mood_wav_", suffix=".wav")
            os.close(fd_wav)
            if not _convert_to_wav_ffmpeg(temp_in, temp_wav):
                return jsonify(
                    {"ok": False, "error": "Could not decode audio format via ffmpeg."}
                ), 422
            wav_to_use = temp_wav

        audio_emotion, confidence = _predict_audio_emotion(wav_to_use)
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "Audio decoding timed out."}), 504
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Mood analysis failed: {exc}"}), 500
    finally:
        for tmp in (temp_in, temp_wav):
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    text_signal, text_severity = _detect_text_signal(transcript)
    risk_level = _compute_risk_level(audio_emotion, confidence, text_severity)
    snippet = transcript[:180]
    created_at = datetime.now(IST).isoformat()

    # Keep stored `emotion` as the model's acoustic emotion rounded nicely.
    conf_rounded = round(float(confidence), 4)
    conn.execute(
        """
        INSERT INTO mood_logs
            (elder_id, emotion, confidence, risk_level, audio_emotion, text_signal, transcript_snippet, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(elder_id),
            audio_emotion,
            conf_rounded,
            risk_level,
            audio_emotion,
            text_signal,
            snippet,
            created_at,
        ),
    )
    conn.commit()

    return jsonify(
        {
            "ok": True,
            "emotion": audio_emotion,
            "confidence": conf_rounded,
            "risk_level": risk_level,
            "text_signal": text_signal,
        }
    ), 200


@mood_detection_bp.route("/api/caregiver/mood/summary", methods=["GET"])
@role_required("caregiver")
def mood_summary():
    """Return caregiver-scoped daily emotion counts, dominant mood, and wellbeing alert."""
    conn = get_db()
    ensure_mood_table(conn)

    requested_elder_id = request.args.get("elder_id")
    elder_id, err_status, err_msg = get_authorized_elder_id(conn, requested_elder_id)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if elder_id is None:
        return jsonify(
            {
                "ok": True,
                "elder_id": None,
                "days": 7,
                "total_samples": 0,
                "dominant_mood": None,
                "wellbeing_alert": False,
                "daily_counts": [],
                "emotion_totals": {},
                "concerning_snippets": [],
                "high_risk_days_last_3": 0,
            }
        ), 200

    try:
        days = int(request.args.get("days", 7))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 90))

    now_ist = datetime.now(IST)
    cutoff_iso = (now_ist - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    last_3_dates = {
        (now_ist - timedelta(days=offset)).date().isoformat()
        for offset in range(3)
    }

    rows = conn.execute(
        """
        SELECT id, emotion, confidence, risk_level, audio_emotion, text_signal, transcript_snippet, created_at
        FROM mood_logs
        WHERE elder_id = ? AND created_at >= ?
        ORDER BY created_at DESC
        """,
        (int(elder_id), cutoff_iso),
    ).fetchall()

    emotion_totals: Counter[str] = Counter()
    daily_map: dict[str, Counter[str]] = defaultdict(Counter)
    high_risk_days_last_3: set[str] = set()
    concerning_snippets: list[dict[str, Any]] = []

    for row in rows:
        emo = str(row["emotion"] or "calm")
        risk = str(row["risk_level"] or "low")
        created_raw = str(row["created_at"] or "")
        day_key = created_raw[:10] if len(created_raw) >= 10 else now_ist.date().isoformat()

        emotion_totals[emo] += 1
        daily_map[day_key][emo] += 1

        if risk == "high" and day_key in last_3_dates:
            high_risk_days_last_3.add(day_key)

        if risk in {"medium", "high"} and len(concerning_snippets) < 8:
            concerning_snippets.append(
                {
                    "id": int(row["id"]),
                    "emotion": emo,
                    "confidence": round(float(row["confidence"] or 0.0), 3),
                    "risk_level": risk,
                    "text_signal": row["text_signal"],
                    "transcript_snippet": row["transcript_snippet"] or "",
                    "created_at": created_raw,
                }
            )

    dominant_mood = emotion_totals.most_common(1)[0][0] if emotion_totals else None
    wellbeing_alert = bool(
        (dominant_mood in NEGATIVE_EMOTIONS)
        or (len(high_risk_days_last_3) >= 2)
    )

    daily_counts = [
        {"date": d, "counts": dict(sorted(daily_map[d].items())), "total": int(sum(daily_map[d].values()))}
        for d in sorted(daily_map.keys())
    ]

    model_ready, _ = _load_model_lazy()
    return jsonify(
        {
            "ok": True,
            "elder_id": int(elder_id),
            "days": days,
            "model_ready": model_ready,
            "total_samples": len(rows),
            "dominant_mood": dominant_mood,
            "emotion_totals": dict(sorted(emotion_totals.items())),
            "daily_counts": daily_counts,
            "high_risk_days_last_3": len(high_risk_days_last_3),
            "wellbeing_alert": wellbeing_alert,
            "concerning_snippets": concerning_snippets,
        }
    ), 200
