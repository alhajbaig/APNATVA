"""Shared deterministic 182-dim acoustic feature extractor for APNATVA SER.

Imported by both `train_emotion_model.py` and `routes/mood_detection.py`
to guarantee zero training-serving skew.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Union

import librosa
import numpy as np

SAMPLE_RATE = 22050
DURATION = 3.0
TARGET_SAMPLES = int(SAMPLE_RATE * DURATION)
N_MFCC = 40
N_MELS = 128
TRIM_TOP_DB = 25
FEATURE_DIM = N_MFCC + 12 + N_MELS + 1 + 1  # 182


def _pad_or_center_crop(y: np.ndarray, target_len: int = TARGET_SAMPLES) -> np.ndarray:
    """Pad short audio symmetrically or center-crop long audio to target_len."""
    n = len(y)
    if n == target_len:
        return y
    if n < target_len:
        pad_total = target_len - n
        pad_left = pad_total // 2
        pad_right = pad_total - pad_left
        return np.pad(y, (pad_left, pad_right), mode="constant")
    start = (n - target_len) // 2
    return y[start : start + target_len]


def normalize_waveform(y: np.ndarray) -> np.ndarray:
    """Trim silence, pad/center-crop to 3.0s, and safely peak-normalize."""
    if y is None or y.size == 0:
        return np.zeros(TARGET_SAMPLES, dtype=np.float32)

    y = np.asarray(y, dtype=np.float32).flatten()
    y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)

    # Trim leading/trailing silence safely.
    try:
        trimmed, _ = librosa.effects.trim(y, top_db=TRIM_TOP_DB)
        if trimmed.size > 0:
            y = trimmed
    except Exception:
        pass

    y = _pad_or_center_crop(y, TARGET_SAMPLES)

    # Safe peak normalization (avoid division by zero on silent clips).
    peak = float(np.max(np.abs(y)))
    if peak > 1e-6:
        y = y / peak
    else:
        y = np.zeros(TARGET_SAMPLES, dtype=np.float32)

    return np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def load_and_normalize_audio(
    source_path_or_bytes: Union[str, Path, bytes, bytearray, io.BytesIO],
) -> np.ndarray:
    """Load mono audio at 22050 Hz, trim silence, pad/crop to 3.0s, peak-normalize."""
    if isinstance(source_path_or_bytes, (bytes, bytearray)):
        buf: Union[str, Path, io.BytesIO] = io.BytesIO(source_path_or_bytes)
    elif isinstance(source_path_or_bytes, io.BytesIO):
        source_path_or_bytes.seek(0)
        buf = source_path_or_bytes
    else:
        buf = str(source_path_or_bytes)

    y, _ = librosa.load(buf, sr=SAMPLE_RATE, mono=True)
    return normalize_waveform(y)


def extract_features(y: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Extract exact 182-dim float32 acoustic feature vector.

    Layout:
      - MFCC mean (40)
      - Chroma STFT mean (12)
      - Mel spectrogram dB mean (128)
      - Zero-crossing rate mean (1)
      - RMS energy mean (1)
    """
    y = np.asarray(y, dtype=np.float32).flatten()
    if y.size == 0:
        return np.zeros(FEATURE_DIM, dtype=np.float32)
    y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)

    # Ensure minimum length for STFT windowing.
    if y.size < 2048:
        y = np.pad(y, (0, 2048 - y.size), mode="constant")

    stft = np.abs(librosa.stft(y))

    mfcc = np.mean(librosa.feature.mfcc(y=y, sr=sr, n_mfcc=N_MFCC), axis=1)
    chroma = np.mean(librosa.feature.chroma_stft(S=stft, sr=sr), axis=1)
    mel = librosa.feature.melspectrogram(y=y, sr=sr, n_mels=N_MELS)
    mel_db = np.mean(librosa.power_to_db(mel, ref=np.max), axis=1)
    zcr = np.array([float(np.mean(librosa.feature.zero_crossing_rate(y=y)))], dtype=np.float32)
    rms = np.array([float(np.mean(librosa.feature.rms(y=y)))], dtype=np.float32)

    feats = np.concatenate([mfcc, chroma, mel_db, zcr, rms], axis=0).astype(np.float32)
    feats = np.nan_to_num(feats, nan=0.0, posinf=0.0, neginf=0.0)
    if feats.shape[0] != FEATURE_DIM:
        raise ValueError(f"Expected feature vector of length {FEATURE_DIM}, got {feats.shape[0]}")
    return feats
