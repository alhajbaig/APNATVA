"""Leak-free, reproducible Speech Emotion Recognition (SER) training pipeline.

Trains on RAVDESS + CREMA-D inside DATASETS/ using the shared 182-dim extractor
from `services/ser_features.py` to guarantee zero training-serving skew.

Pipeline:
  1. Auto-detect RAVDESS & CREMA-D wav files, deduplicate mirror folders, skip corrupt/0-byte.
  2. Strict speaker-aware split FIRST via GroupShuffleSplit (grouped by actor_id).
  3. Extract & cache clean base features to models/ser_raw_cache.npz.
  4. Apply augmentation (noise, pitch shift ±1.5, time stretch 0.92/1.08) ONLY to train split.
  5. Fit StandardScaler ONLY on training features → models/ser_scaler.pkl.
  6. Train 1D-CNN (TensorFlow/Keras) → models/apnatva_ser_1dcnn.keras,
     or fallback MLPClassifier (scikit-learn) → models/apnatva_ser_mlp.pkl.
  7. Evaluate on 100% clean held-out speaker test set, export confusion matrix & metrics JSON.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import joblib
import librosa
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)
from sklearn.model_selection import GroupShuffleSplit
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.utils.class_weight import compute_class_weight

from services.ser_features import (
    FEATURE_DIM,
    SAMPLE_RATE,
    extract_features,
    load_and_normalize_audio,
    normalize_waveform,
)

BASE_DIR = Path(__file__).resolve().parent
DATASETS_DIR = BASE_DIR / "DATASETS"
MODELS_DIR = BASE_DIR / "models"
RAW_CACHE_PATH = MODELS_DIR / "ser_raw_cache.npz"
AUG_CACHE_PATH = MODELS_DIR / "ser_aug_train_cache.npz"
SCALER_PATH = MODELS_DIR / "ser_scaler.pkl"
LABELS_PATH = MODELS_DIR / "ser_labels.json"
CNN_MODEL_PATH = MODELS_DIR / "apnatva_ser_1dcnn.keras"
MLP_MODEL_PATH = MODELS_DIR / "apnatva_ser_mlp.pkl"
CM_PATH = MODELS_DIR / "confusion_matrix.png"
METRICS_PATH = MODELS_DIR / "training_metrics.json"

RAVDESS_MAP: dict[str, str] = {
    "01": "calm",
    "02": "calm",
    "03": "happy",
    "08": "happy",
    "04": "sad_lonely",
    "05": "stressed_angry",
    "07": "stressed_angry",
    "06": "anxious_fear",
}

CREMAD_MAP: dict[str, str] = {
    "NEU": "calm",
    "HAP": "happy",
    "SAD": "sad_lonely",
    "ANG": "stressed_angry",
    "DIS": "stressed_angry",
    "FEA": "anxious_fear",
}

RAVDESS_RE = re.compile(r"^(\d{2})-(\d{2})-(\d{2})-(\d{2})-(\d{2})-(\d{2})-(\d{2})\.wav$", re.I)
CREMAD_RE = re.compile(r"^(\d{4})_([A-Z]{3})_([A-Z]{3})_([A-Z]{2})\.wav$", re.I)

SORTED_LABELS: list[str] = [
    "anxious_fear",
    "calm",
    "happy",
    "sad_lonely",
    "stressed_angry",
]

RANDOM_SEED = 42
IST = ZoneInfo("Asia/Kolkata")


def discover_dataset_files(root: Path = DATASETS_DIR) -> tuple[list[dict[str, str]], int, int]:
    """Recursively discover RAVDESS & CREMA-D .wav files, deduplicating mirror copies."""
    if not root.exists():
        raise FileNotFoundError(f"Datasets folder not found: {root}")

    records: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str]] = set()
    duplicate_count = 0
    skipped_unmapped = 0

    all_wavs = sorted(root.rglob("*.wav"))
    for wav_path in all_wavs:
        if not wav_path.is_file():
            continue
        try:
            if wav_path.stat().st_size == 0:
                skipped_unmapped += 1
                continue
        except OSError:
            skipped_unmapped += 1
            continue

        fname = wav_path.name
        m_rav = RAVDESS_RE.match(fname)
        if m_rav:
            emo_code = m_rav.group(3)
            actor_code = m_rav.group(7)
            label = RAVDESS_MAP.get(emo_code)
            if not label:
                skipped_unmapped += 1
                continue
            dedup_key = ("ravdess", fname.lower())
            if dedup_key in seen_keys:
                duplicate_count += 1
                continue
            seen_keys.add(dedup_key)
            records.append(
                {
                    "path": str(wav_path),
                    "dataset": "ravdess",
                    "actor_id": f"RAV_{actor_code}",
                    "label": label,
                }
            )
            continue

        m_cre = CREMAD_RE.match(fname)
        if m_cre:
            actor_code = m_cre.group(1)
            emo_code = m_cre.group(3).upper()
            label = CREMAD_MAP.get(emo_code)
            if not label:
                skipped_unmapped += 1
                continue
            dedup_key = ("cremad", fname.lower())
            if dedup_key in seen_keys:
                duplicate_count += 1
                continue
            seen_keys.add(dedup_key)
            records.append(
                {
                    "path": str(wav_path),
                    "dataset": "cremad",
                    "actor_id": f"CRE_{actor_code}",
                    "label": label,
                }
            )
            continue

        skipped_unmapped += 1

    return records, duplicate_count, skipped_unmapped


def _extract_single_base(path_str: str) -> np.ndarray | None:
    """Worker: load, normalize, and extract 182-dim base feature vector."""
    try:
        y = load_and_normalize_audio(path_str)
        feats = extract_features(y, SAMPLE_RATE)
        if feats.shape != (FEATURE_DIM,) or not np.all(np.isfinite(feats)):
            return None
        return feats
    except Exception:
        return None


def _add_gaussian_noise(y: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Add light SNR-scaled Gaussian noise safely (20–30 dB SNR)."""
    sig_power = float(np.mean(y ** 2))
    if sig_power < 1e-8:
        return y
    snr_db = float(rng.uniform(20.0, 30.0))
    noise_power = sig_power / (10.0 ** (snr_db / 10.0))
    noise = rng.normal(0.0, np.sqrt(noise_power), size=y.shape).astype(np.float32)
    return normalize_waveform(y + noise)


def _extract_single_aug(args: tuple[str, int, int]) -> list[np.ndarray]:
    """Worker: create 3 realistic mic-robust augmentations for one TRAINING clip."""
    path_str, label_idx, seed = args
    rng = np.random.default_rng(seed)
    results: list[np.ndarray] = []
    try:
        y = load_and_normalize_audio(path_str)
    except Exception:
        return results

    # 1. Light Gaussian noise
    try:
        y_noise = _add_gaussian_noise(y, rng)
        f_noise = extract_features(y_noise, SAMPLE_RATE)
        if f_noise.shape == (FEATURE_DIM,) and np.all(np.isfinite(f_noise)):
            results.append(f_noise)
    except Exception:
        pass

    # 2. Slight pitch shift (±1.5 semitones)
    try:
        n_steps = float(rng.choice([-1.5, 1.5]))
        y_pitch = normalize_waveform(librosa.effects.pitch_shift(y=y, sr=SAMPLE_RATE, n_steps=n_steps))
        f_pitch = extract_features(y_pitch, SAMPLE_RATE)
        if f_pitch.shape == (FEATURE_DIM,) and np.all(np.isfinite(f_pitch)):
            results.append(f_pitch)
    except Exception:
        pass

    # 3. Slight time stretch (0.92x or 1.08x)
    try:
        rate = float(rng.choice([0.92, 1.08]))
        y_stretch = normalize_waveform(librosa.effects.time_stretch(y=y, rate=rate))
        f_stretch = extract_features(y_stretch, SAMPLE_RATE)
        if f_stretch.shape == (FEATURE_DIM,) and np.all(np.isfinite(f_stretch)):
            results.append(f_stretch)
    except Exception:
        pass

    del label_idx
    return results


def _build_or_load_base_cache(
    records: list[dict[str, str]],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]:
    """Load cached base features if matching dataset size, else extract in parallel."""
    label_to_idx = {lbl: i for i, lbl in enumerate(SORTED_LABELS)}

    if RAW_CACHE_PATH.exists():
        try:
            cache = np.load(RAW_CACHE_PATH, allow_pickle=False)
            if (
                int(cache["source_count"]) == len(records)
                and cache["X"].shape[1] == FEATURE_DIM
                and list(cache["labels"]) == SORTED_LABELS
            ):
                print(f"[CACHE] Loaded base features from {RAW_CACHE_PATH} ({len(cache['X'])} clips).")
                return (
                    cache["X"].astype(np.float32),
                    cache["y"].astype(np.int64),
                    cache["actor_ids"],
                    cache["datasets"],
                    cache["paths"],
                    int(cache["skipped_corrupt"]),
                )
        except Exception as exc:
            print(f"[CACHE] Ignoring stale cache ({exc}); rebuilding...")

    workers = max(1, min((os.cpu_count() or 4) - 1, 8))
    print(f"[EXTRACT] Extracting 182-dim base features for {len(records)} unique clips (workers={workers})...")
    t0 = time.time()

    X_list: list[np.ndarray] = []
    y_list: list[int] = []
    actor_list: list[str] = []
    ds_list: list[str] = []
    path_list: list[str] = []
    skipped_corrupt = 0

    with ProcessPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(_extract_single_base, rec["path"]): rec
            for rec in records
        }
        done = 0
        for fut in as_completed(future_map):
            rec = future_map[fut]
            feats = fut.result()
            done += 1
            if feats is None:
                skipped_corrupt += 1
            else:
                X_list.append(feats)
                y_list.append(label_to_idx[rec["label"]])
                actor_list.append(rec["actor_id"])
                ds_list.append(rec["dataset"])
                path_list.append(rec["path"])
            if done % 500 == 0 or done == len(records):
                elapsed = time.time() - t0
                print(f"  -> {done}/{len(records)} done ({elapsed:.1f}s, skipped_corrupt={skipped_corrupt})")

    X = np.vstack(X_list).astype(np.float32)
    y = np.asarray(y_list, dtype=np.int64)
    actor_ids = np.asarray(actor_list)
    datasets = np.asarray(ds_list)
    paths = np.asarray(path_list)

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        RAW_CACHE_PATH,
        X=X,
        y=y,
        actor_ids=actor_ids,
        datasets=datasets,
        paths=paths,
        labels=np.asarray(SORTED_LABELS),
        source_count=np.asarray(len(records), dtype=np.int64),
        skipped_corrupt=np.asarray(skipped_corrupt, dtype=np.int64),
    )
    print(f"[CACHE] Saved base features to {RAW_CACHE_PATH}.")
    return X, y, actor_ids, datasets, paths, skipped_corrupt


def _build_or_load_train_augmentations(
    train_paths: np.ndarray,
    train_labels: np.ndarray,
    train_actors_arr: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generate/cache augmentation features STRICTLY for the training split."""
    if AUG_CACHE_PATH.exists():
        try:
            cache = np.load(AUG_CACHE_PATH, allow_pickle=False)
            if (
                int(cache["train_count"]) == len(train_paths)
                and int(cache["seed"]) == RANDOM_SEED
                and cache["X_aug"].shape[1] == FEATURE_DIM
                and "actor_ids_aug" in cache
            ):
                print(
                    f"[CACHE] Loaded train-only augmentations from {AUG_CACHE_PATH} "
                    f"({len(cache['X_aug'])} augmented samples)."
                )
                return (
                    cache["X_aug"].astype(np.float32),
                    cache["y_aug"].astype(np.int64),
                    cache["actor_ids_aug"],
                )
        except Exception as exc:
            print(f"[CACHE] Ignoring stale augmentation cache ({exc}); rebuilding...")

    workers = max(1, min((os.cpu_count() or 4) - 1, 8))
    print(
        f"[AUGMENT] Generating train-ONLY augmentations (noise + pitch ±1.5 + stretch 0.92/1.08) "
        f"for {len(train_paths)} train clips (workers={workers})..."
    )
    t0 = time.time()

    tasks = [
        (str(p), int(lbl), RANDOM_SEED + idx * 31)
        for idx, (p, lbl) in enumerate(zip(train_paths, train_labels))
    ]
    actor_lookup = [str(a) for a in train_actors_arr]
    X_aug_list: list[np.ndarray] = []
    y_aug_list: list[int] = []
    actor_aug_list: list[str] = []

    with ProcessPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(_extract_single_aug, t): (t[1], actor_lookup[idx])
            for idx, t in enumerate(tasks)
        }
        done = 0
        for fut in as_completed(future_map):
            lbl, actor = future_map[fut]
            feats_batch = fut.result()
            done += 1
            for f in feats_batch:
                X_aug_list.append(f)
                y_aug_list.append(lbl)
                actor_aug_list.append(actor)
            if done % 500 == 0 or done == len(tasks):
                elapsed = time.time() - t0
                print(f"  -> {done}/{len(tasks)} train clips augmented ({len(X_aug_list)} samples, {elapsed:.1f}s)")

    X_aug = np.vstack(X_aug_list).astype(np.float32) if X_aug_list else np.empty((0, FEATURE_DIM), dtype=np.float32)
    y_aug = np.asarray(y_aug_list, dtype=np.int64)
    actor_ids_aug = np.asarray(actor_aug_list)

    np.savez_compressed(
        AUG_CACHE_PATH,
        X_aug=X_aug,
        y_aug=y_aug,
        actor_ids_aug=actor_ids_aug,
        train_count=np.asarray(len(train_paths), dtype=np.int64),
        seed=np.asarray(RANDOM_SEED, dtype=np.int64),
    )
    print(f"[CACHE] Saved train-only augmentations to {AUG_CACHE_PATH}.")
    return X_aug, y_aug, actor_ids_aug


def _save_confusion_matrix(y_true: np.ndarray, y_pred: np.ndarray) -> None:
    """Export a clean, labeled confusion matrix heatmap PNG."""
    cm = confusion_matrix(y_true, y_pred, labels=list(range(len(SORTED_LABELS))))
    cm_norm = np.divide(
        cm.astype(np.float64),
        np.maximum(cm.sum(axis=1, keepdims=True), 1),
    )

    fig, ax = plt.subplots(figsize=(8.2, 6.8), dpi=150)
    try:
        import seaborn as sns

        annot = np.empty_like(cm, dtype=object)
        for i in range(cm.shape[0]):
            for j in range(cm.shape[1]):
                annot[i, j] = f"{cm[i, j]}\n({cm_norm[i, j] * 100:.1f}%)"

        sns.heatmap(
            cm_norm,
            annot=annot,
            fmt="",
            cmap="Blues",
            xticklabels=SORTED_LABELS,
            yticklabels=SORTED_LABELS,
            vmin=0.0,
            vmax=1.0,
            cbar_kws={"label": "Recall (Row Normalized)"},
            linewidths=0.6,
            linecolor="#E2E8F0",
            ax=ax,
        )
    except Exception:
        im = ax.imshow(cm_norm, cmap="Blues", vmin=0.0, vmax=1.0)
        fig.colorbar(im, ax=ax, label="Recall (Row Normalized)")
        ax.set_xticks(range(len(SORTED_LABELS)), SORTED_LABELS)
        ax.set_yticks(range(len(SORTED_LABELS)), SORTED_LABELS)
        for i in range(cm.shape[0]):
            for j in range(cm.shape[1]):
                color = "white" if cm_norm[i, j] > 0.55 else "#0A0F1C"
                ax.text(j, i, f"{cm[i, j]}\n({cm_norm[i, j]*100:.1f}%)", ha="center", va="center", color=color, fontsize=8)

    ax.set_xlabel("Predicted Emotion", fontsize=11, fontweight="bold", labelpad=8)
    ax.set_ylabel("True Emotion", fontsize=11, fontweight="bold", labelpad=8)
    ax.set_title("APNATVA SER — Speaker-Held-Out Test Confusion Matrix", fontsize=12, fontweight="bold", pad=12)
    plt.xticks(rotation=25, ha="right", fontsize=9)
    plt.yticks(rotation=0, fontsize=9)
    plt.tight_layout()
    fig.savefig(CM_PATH, bbox_inches="tight")
    plt.close(fig)


def _train_1dcnn(
    X_train_s: np.ndarray,
    y_train: np.ndarray,
    groups_train_all: np.ndarray,
    X_test_s: np.ndarray,
    y_test: np.ndarray,
    class_weight_dict: dict[int, float],
) -> tuple[np.ndarray, str, dict[str, Any]]:
    """Train specified TensorFlow/Keras 1D-CNN on (182, 1) vectors."""
    import tensorflow as tf

    tf.random.set_seed(RANDOM_SEED)
    np.random.seed(RANDOM_SEED)

    # Keep reference to y_train_all and inner_val naming cleanly
    y_train_all = y_train
    num_classes = len(SORTED_LABELS)
    X_tr = X_train_s[..., np.newaxis].astype(np.float32)
    X_te = X_test_s[..., np.newaxis].astype(np.float32)
    y_tr_oh = tf.keras.utils.to_categorical(y_train, num_classes=num_classes)
    del y_test

    model = tf.keras.Sequential(
        [
            tf.keras.layers.Input(shape=(FEATURE_DIM, 1)),
            tf.keras.layers.Conv1D(256, 5, padding="same", activation="relu"),
            tf.keras.layers.BatchNormalization(),
            tf.keras.layers.MaxPooling1D(2),
            tf.keras.layers.Dropout(0.3),
            tf.keras.layers.Conv1D(128, 5, padding="same", activation="relu"),
            tf.keras.layers.BatchNormalization(),
            tf.keras.layers.MaxPooling1D(2),
            tf.keras.layers.Dropout(0.3),
            tf.keras.layers.Conv1D(64, 3, padding="same", activation="relu"),
            tf.keras.layers.GlobalAveragePooling1D(),
            tf.keras.layers.Dense(64, activation="relu"),
            tf.keras.layers.Dropout(0.3),
            tf.keras.layers.Dense(num_classes, activation="softmax"),
        ]
    )

    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=1e-3),
        loss="categorical_crossentropy",
        metrics=["accuracy"],
    )

    callbacks = [
        tf.keras.callbacks.EarlyStopping(
            monitor="val_loss",
            patience=8,
            restore_best_weights=True,
        ),
        tf.keras.callbacks.ReduceLROnPlateau(
            monitor="val_loss",
            factor=0.5,
            patience=4,
            min_lr=1e-5,
        ),
    ]

    # STRICT SPEAKER-AWARE INNER VALIDATION SPLIT from train_actors ONLY (never peek at test set!)
    inner_splitter = GroupShuffleSplit(n_splits=1, test_size=0.15, random_state=RANDOM_SEED + 7)
    tr_sub_idx, val_sub_idx = next(inner_splitter.split(X_tr, y_train_all, groups=groups_train_all))
    X_fit = X_tr[tr_sub_idx]
    y_fit = y_tr_oh[tr_sub_idx]
    X_val = X_tr[val_sub_idx]
    y_val = y_tr_oh[val_sub_idx]
    sample_weights = np.array([class_weight_dict[int(lbl)] for lbl in y_train_all[tr_sub_idx]], dtype=np.float32)

    history = model.fit(
        X_fit,
        y_fit,
        validation_data=(X_val, y_val),
        epochs=60,
        batch_size=64,
        sample_weight=sample_weights,
        callbacks=callbacks,
        verbose=2,
    )

    model.save(str(CNN_MODEL_PATH))
    if MLP_MODEL_PATH.exists():
        MLP_MODEL_PATH.unlink(missing_ok=True)

    probs = model.predict(X_te, verbose=0)
    y_pred = np.argmax(probs, axis=1)
    extra = {
        "epochs_trained": len(history.history.get("loss", [])),
        "best_val_accuracy": float(max(history.history.get("val_accuracy", [0.0]))),
        "model_path": str(CNN_MODEL_PATH.relative_to(BASE_DIR)).replace("\\", "/"),
    }
    return y_pred, "1D-CNN (TensorFlow/Keras)", extra


def _train_mlp_fallback(
    X_train_s: np.ndarray,
    y_train: np.ndarray,
    X_test_s: np.ndarray,
    class_weight_dict: dict[int, float],
) -> tuple[np.ndarray, str, dict[str, Any]]:
    """Fallback scikit-learn MLPClassifier if TensorFlow is unavailable."""
    print("[MODEL] Training scikit-learn MLPClassifier fallback...")
    sample_weights = np.array([class_weight_dict[int(lbl)] for lbl in y_train], dtype=np.float32)

    clf = MLPClassifier(
        hidden_layer_sizes=(256, 128, 64),
        activation="relu",
        solver="adam",
        alpha=1e-3,
        batch_size=128,
        learning_rate_init=1e-3,
        max_iter=120,
        early_stopping=True,
        validation_fraction=0.12,
        n_iter_no_change=12,
        random_state=RANDOM_SEED,
        verbose=True,
    )
    try:
        clf.fit(X_train_s, y_train, sample_weight=sample_weights)
    except TypeError:
        clf.fit(X_train_s, y_train)

    joblib.dump(clf, MLP_MODEL_PATH)
    y_pred = clf.predict(X_test_s)
    extra = {
        "epochs_trained": int(getattr(clf, "n_iter_", 0)),
        "model_path": str(MLP_MODEL_PATH.relative_to(BASE_DIR)).replace("\\", "/"),
    }
    return y_pred, "MLPClassifier (scikit-learn fallback)", extra


def main() -> int:
    start_time = time.time()
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 68)
    print("APNATVA — Speech Emotion Recognition (SER) Leak-Free Pipeline")
    print("=" * 68)

    records, duplicate_count, skipped_unmapped = discover_dataset_files(DATASETS_DIR)
    if not records:
        print("ERROR: No valid RAVDESS or CREMA-D .wav files found in DATASETS/.")
        return 1

    ds_counts = Counter(r["dataset"] for r in records)
    cls_counts = Counter(r["label"] for r in records)
    actor_counts = len({r["actor_id"] for r in records})

    print(f"\n[DATASET] Discovered {len(records)} unique valid clips across {actor_counts} actors")
    print(f"  - RAVDESS unique clips : {ds_counts.get('ravdess', 0)}")
    print(f"  - CREMA-D unique clips : {ds_counts.get('cremad', 0)}")
    print(f"  - Duplicates ignored   : {duplicate_count}")
    print(f"  - Unmapped/0-byte skip : {skipped_unmapped}")
    print("  - Class distribution   :", dict(sorted(cls_counts.items())))

    X_base, y_base, actor_ids, datasets, paths, skipped_corrupt = _build_or_load_base_cache(records)

    final_ds_counts = Counter(str(d) for d in datasets)
    final_cls_counts = Counter(SORTED_LABELS[int(i)] for i in y_base)
    print(f"\n[CLEAN] Loaded {len(X_base)} clips (corrupt skipped: {skipped_corrupt})")
    print("  - Per-dataset loaded   :", dict(sorted(final_ds_counts.items())))
    print("  - Class distribution   :", dict(sorted(final_cls_counts.items())))

    # STRICT SPEAKER-AWARE SPLIT FIRST (zero actor overlap)
    splitter = GroupShuffleSplit(n_splits=1, test_size=0.20, random_state=RANDOM_SEED)
    train_idx, test_idx = next(splitter.split(X_base, y_base, groups=actor_ids))

    train_actors = set(str(a) for a in actor_ids[train_idx])
    test_actors = set(str(a) for a in actor_ids[test_idx])
    assert train_actors.isdisjoint(test_actors), "DATA LEAKAGE DETECTED: overlapping actors!"

    print(
        f"\n[SPLIT] GroupShuffleSplit (80/20 by actor_id): "
        f"train={len(train_idx)} clips ({len(train_actors)} actors), "
        f"test={len(test_idx)} clips ({len(test_actors)} actors), overlap=0"
    )

    X_train_base = X_base[train_idx]
    y_train_base = y_base[train_idx]
    train_paths = paths[train_idx]

    X_test_clean = X_base[test_idx]
    y_test_clean = y_base[test_idx]

    # TRAINING-ONLY DATA AUGMENTATION
    X_train_aug, y_train_aug, groups_train_aug = _build_or_load_train_augmentations(
        train_paths, y_train_base, actor_ids[train_idx]
    )

    X_train_all = np.vstack([X_train_base, X_train_aug]).astype(np.float32)
    y_train_all = np.concatenate([y_train_base, y_train_aug]).astype(np.int64)
    groups_train_all = np.concatenate([actor_ids[train_idx], groups_train_aug])
    print(
        f"[TRAIN SET] Base={len(X_train_base)} + Augmented={len(X_train_aug)} "
        f"= {len(X_train_all)} total train samples (test stays 100% clean: {len(X_test_clean)})"
    )

    # Fit StandardScaler ONLY on training features
    scaler = StandardScaler()
    X_train_s = np.nan_to_num(scaler.fit_transform(X_train_all)).astype(np.float32)
    X_test_s = np.nan_to_num(scaler.transform(X_test_clean)).astype(np.float32)

    joblib.dump(scaler, SCALER_PATH)
    LABELS_PATH.write_text(json.dumps(SORTED_LABELS, indent=2), encoding="utf-8")

    classes_arr = np.arange(len(SORTED_LABELS))
    weights = compute_class_weight(class_weight="balanced", classes=classes_arr, y=y_train_all)
    class_weight_dict = {int(c): float(w) for c, w in zip(classes_arr, weights)}
    print("[WEIGHTS] Balanced class weights:", {SORTED_LABELS[k]: round(v, 3) for k, v in class_weight_dict.items()})

    # Primary: 1D-CNN (TensorFlow/Keras); Fallback: MLPClassifier (scikit-learn)
    tf_available = False
    try:
        import tensorflow as tf  # noqa: F401

        tf_available = True
    except Exception as exc:
        print(f"[MODEL] TensorFlow unavailable ({exc}); will use MLPClassifier fallback.")

    if tf_available:
        try:
            y_pred, model_used, model_extra = _train_1dcnn(
                X_train_s, y_train_all, groups_train_all, X_test_s, y_test_clean, class_weight_dict
            )
        except Exception as exc:
            print(f"[MODEL] 1D-CNN training failed ({exc}); falling back to MLPClassifier.")
            y_pred, model_used, model_extra = _train_mlp_fallback(
                X_train_s, y_train_all, X_test_s, class_weight_dict
            )
    else:
        y_pred, model_used, model_extra = _train_mlp_fallback(
            X_train_s, y_train_all, X_test_s, class_weight_dict
        )

    # Metrics on 100% clean held-out speaker test set
    acc = float(accuracy_score(y_test_clean, y_pred))
    macro_f1 = float(f1_score(y_test_clean, y_pred, average="macro", zero_division=0))
    weighted_f1 = float(f1_score(y_test_clean, y_pred, average="weighted", zero_division=0))
    cls_report = classification_report(
        y_test_clean,
        y_pred,
        target_names=SORTED_LABELS,
        output_dict=True,
        zero_division=0,
    )
    class_wise_f1 = {
        lbl: round(float(cls_report[lbl]["f1-score"]), 4)
        for lbl in SORTED_LABELS
    }

    _save_confusion_matrix(y_test_clean, y_pred)

    metrics = {
        "model_type": model_used,
        "timestamp_ist": datetime.now(IST).isoformat(),
        "duration_seconds": round(time.time() - start_time, 1),
        "feature_dim": FEATURE_DIM,
        "sample_rate": SAMPLE_RATE,
        "labels": SORTED_LABELS,
        "dataset_counts": {
            "ravdess_loaded": int(final_ds_counts.get("ravdess", 0)),
            "cremad_loaded": int(final_ds_counts.get("cremad", 0)),
            "total_loaded": int(len(X_base)),
            "duplicates_ignored": int(duplicate_count),
            "unmapped_or_empty_skipped": int(skipped_unmapped),
            "corrupt_skipped": int(skipped_corrupt),
        },
        "class_distribution": {k: int(v) for k, v in sorted(final_cls_counts.items())},
        "split": {
            "strategy": "GroupShuffleSplit(test_size=0.20, random_state=42) by actor_id",
            "train_actors": len(train_actors),
            "test_actors": len(test_actors),
            "actor_overlap": 0,
            "train_base_clips": int(len(X_train_base)),
            "train_augmented_clips": int(len(X_train_aug)),
            "train_total_samples": int(len(X_train_all)),
            "test_clean_clips": int(len(X_test_clean)),
        },
        "metrics": {
            "accuracy": round(acc, 4),
            "macro_f1": round(macro_f1, 4),
            "weighted_f1": round(weighted_f1, 4),
            "class_wise_f1": class_wise_f1,
        },
        "artifacts": {
            "model": model_extra.get("model_path"),
            "scaler": str(SCALER_PATH.relative_to(BASE_DIR)).replace("\\", "/"),
            "labels": str(LABELS_PATH.relative_to(BASE_DIR)).replace("\\", "/"),
            "confusion_matrix": str(CM_PATH.relative_to(BASE_DIR)).replace("\\", "/"),
            "metrics": str(METRICS_PATH.relative_to(BASE_DIR)).replace("\\", "/"),
            "raw_cache": str(RAW_CACHE_PATH.relative_to(BASE_DIR)).replace("\\", "/"),
        },
        "model_extra": model_extra,
    }

    METRICS_PATH.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    print("\n" + "=" * 68)
    print(f"DONE in {metrics['duration_seconds']}s — {model_used}")
    print(f"  Test Accuracy : {acc:.4f} ({acc * 100:.2f}%)")
    print(f"  Macro-F1      : {macro_f1:.4f}")
    print(f"  Weighted-F1   : {weighted_f1:.4f}")
    print("  Class-wise F1 :", class_wise_f1)
    print(f"  Artifacts     : {list(metrics['artifacts'].values())}")
    print("=" * 68)
    return 0


if __name__ == "__main__":
    sys.exit(main())
