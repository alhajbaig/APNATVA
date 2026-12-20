"""Feature 2 — Ultra-Accurate Prescription OCR Studio Blueprint.

Endpoints:
  POST /api/caregiver/prescription/scan
  POST /api/caregiver/prescription/confirm

4-Stage Pipeline:
  1. Safe upload validation + Pillow preprocessing (EXIF transpose, blur/brightness
     quality heuristics, upscale <1400px, autocontrast, UnsharpMask) in memory.
  2. Structured Vision LLM extraction reusing .env GROQ_API_KEY + Indian prescription
     shorthand deterministic verification (OD, BD, 1-0-1, TID/TDS, QID, HS, BBF/AC, PC, SOS).
  3. Clinical safety checks: difflib fuzzy duplicate detection (>= 0.80) against
     the active elder's existing medications + dosage/time sanity flags.
  4. Human-in-the-loop confirm endpoint -> single parameterized SQLite transaction.

ZERO modifications to talk.js, caregiver_voice.js, saathi_api.py, SOS,
DB schemas, or auth helpers.
"""

from __future__ import annotations

import base64
import difflib
import io
import json
import os
import re
import sqlite3
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request, session

from agents import groq_client, medication_agent
from config import Config
from database.db import get_db
from services.audit_logger import log_agent_action
from services.auth_helpers import (
    caregiver_owns_elder,
    get_authorized_elder_id,
    get_caregiver_row_for_user,
    get_elder_by_id,
    login_required,
    role_required,
)
from services.notifier import notify_elder

prescription_ocr_bp = Blueprint("prescription_ocr", __name__)
IST = ZoneInfo("Asia/Kolkata")

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
ALLOWED_MIMES = frozenset({"image/jpeg", "image/jpg", "image/png", "image/webp"})
DUP_THRESHOLD = 0.80

_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

_VISION_PROMPT = """You are a meticulous clinical prescription transcription assistant.
Carefully read the attached handwritten or printed medical prescription image.

STRICT MEDICAL SAFETY RULES:
- NEVER invent, guess, or hallucinate drug names that are unreadable.
- If a word or strength is unclear, include your best literal reading and set "confidence": "low" with a short "uncertainty_note".
- Use "high" only when printed/crystal-clear, "medium" when slightly messy handwriting, "low" when ambiguous.
- Capture Indian prescription frequency codes accurately if visible (OD, BD, 1-0-1, TID, TDS, 1-1-1, QID, HS, BBF, AC, PC, SOS).
- Return ONLY valid JSON with this exact schema (no markdown fences, no commentary):
{
  "doctor_name": "",
  "clinic_name": "",
  "prescription_date": "",
  "diagnosis_notes": "",
  "quality_warning": null,
  "medicines": [
    {
      "name": "Paracetamol",
      "strength": "500 mg",
      "dosage": "1 tablet",
      "frequency_code": "1-0-1",
      "timing": "After meal",
      "suggested_times": ["09:00", "21:00"],
      "duration_days": 5,
      "notes": "After breakfast and dinner",
      "confidence": "high",
      "uncertainty_note": ""
    }
  ]
}"""


def _now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _fmt_time_label(hhmm: str) -> str:
    try:
        return datetime.strptime(hhmm, "%H:%M").strftime("%I:%M %p")
    except ValueError:
        return hhmm


def _expand_indian_shorthand(med: dict[str, Any]) -> dict[str, Any]:
    """Deterministically normalize Indian Rx shorthand codes & suggested IST times."""
    code = str(med.get("frequency_code") or "").strip().upper().replace(" ", "")
    timing_raw = str(med.get("timing") or "").strip()
    notes_raw = str(med.get("notes") or "").strip()
    combined = f"{code} {timing_raw} {notes_raw}".upper()

    times: list[str] = []
    for t in med.get("suggested_times") or []:
        m = _HHMM_RE.match(str(t or "").strip())
        if m:
            times.append(f"{int(m.group(1)):02d}:{int(m.group(2)):02d}")

    expansion_parts: list[str] = []
    if "SOS" in code or "PRN" in code:
        expansion_parts.append("As Needed / SOS")
        med["is_sos_prn"] = True
        if not times:
            times = ["09:00"]
    elif code in {"OD", "1-0-0", "0-0-1", "0-1-0", "QD"}:
        expansion_parts.append("1×/day")
        if not times:
            if code == "0-0-1":
                times = ["21:00"]
            elif code == "0-1-0":
                times = ["13:30"]
            else:
                times = ["09:00"]
    elif code in {"BD", "BID", "1-0-1", "1-0-1-0"}:
        expansion_parts.append("2×/day")
        if not times:
            times = ["09:00", "21:00"]
    elif code in {"TID", "TDS", "1-1-1"}:
        expansion_parts.append("3×/day")
        if not times:
            times = ["08:30", "14:00", "21:00"]
    elif code in {"QID", "1-1-1-1"}:
        expansion_parts.append("4×/day")
        if not times:
            times = ["08:00", "13:00", "18:00", "22:00"]
    elif "HS" in code or "BEDTIME" in combined:
        expansion_parts.append("At bedtime")
        if not times:
            times = ["22:00"]

    if any(tok in combined for tok in ("BBF", "AC", "BEFORE MEAL", "BEFORE FOOD", "EMPTY STOMACH")):
        if not timing_raw:
            timing_raw = "Before meal"
        expansion_parts.append("Before meal")
    elif any(tok in combined for tok in ("PC", "AFTER MEAL", "AFTER FOOD", "WITH FOOD")):
        if not timing_raw:
            timing_raw = "After meal"
        expansion_parts.append("After meal")

    if not times:
        times = ["09:00"]

    med["suggested_times"] = list(dict.fromkeys(times))[:4]
    med["timing"] = timing_raw or "After meal"
    med["shorthand_expansion"] = " · ".join(expansion_parts)
    if expansion_parts:
        med["shorthand_expansion"] += f" → {', '.join(med['suggested_times'])}"
    return med


def _preprocess_image(raw_bytes: bytes) -> tuple[bytes, str, dict[str, Any]]:
    """Stage 1: EXIF transpose + quality metrics + enhanced OCR JPEG in memory."""
    from PIL import Image, ImageFilter, ImageOps, ImageStat

    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img).convert("RGB")
    orig_w, orig_h = img.size

    # Quality heuristics on grayscale preview
    gray = img.convert("L")
    mean_brightness = float(ImageStat.Stat(gray).mean[0])
    edges = gray.filter(ImageFilter.FIND_EDGES)
    edge_var = float(ImageStat.Stat(edges).var[0])

    warnings: list[str] = []
    if orig_w < 500 or orig_h < 400:
        warnings.append("Image resolution is low — handwriting may be harder to read.")
    if mean_brightness < 58:
        warnings.append("Image looks very dark — please retake in brighter light for best accuracy.")
    elif mean_brightness > 245:
        warnings.append("Image appears overexposed — try reducing flash glare.")
    if edge_var < 280:
        warnings.append("Image looks blurry or out of focus — please verify every medicine carefully.")

    # Enhanced OCR-ready copy (never alters user's original preview)
    ocr_img = img.copy()
    if ocr_img.width < 1400:
        scale = min(2.2, 1400.0 / max(ocr_img.width, 1))
        ocr_img = ocr_img.resize(
            (int(ocr_img.width * scale), int(ocr_img.height * scale)),
            Image.Resampling.LANCZOS,
        )
    ocr_img = ImageOps.autocontrast(ocr_img, cutoff=0.5)
    ocr_img = ocr_img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=135, threshold=3))

    out = io.BytesIO()
    ocr_img.save(out, format="JPEG", quality=92, optimize=True)
    enhanced_bytes = out.getvalue()

    quality = {
        "width": orig_w,
        "height": orig_h,
        "brightness": round(mean_brightness, 1),
        "sharpness_var": round(edge_var, 1),
        "quality_warning": " ".join(warnings) if warnings else None,
    }
    return enhanced_bytes, "image/jpeg", quality


def _strip_json_fences(raw: str) -> str:
    txt = str(raw or "").strip()
    txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def _call_vision_llm(enhanced_bytes: bytes, mime: str) -> tuple[dict[str, Any] | None, str, str | None]:
    """Stage 2: Reuse existing Groq API key for Vision extraction with clean fallback."""
    api_key = groq_client.get_api_key()
    if not api_key:
        return None, "none", "GROQ_API_KEY is not configured in .env — enter medicines manually below."

    try:
        from groq import Groq  # noqa: PLC0415
    except ImportError:
        return None, "none", "Groq SDK is not installed."

    b64 = base64.b64encode(enhanced_bytes).decode("ascii")
    data_uri = f"data:{mime};base64,{b64}"

    preferred = os.getenv("GROQ_VISION_MODEL", "").strip()
    models = [
        m
        for m in [
            preferred,
            "meta-llama/llama-4-scout-17b-16e-instruct",
            "meta-llama/llama-4-maverick-17b-128e-instruct",
        ]
        if m
    ]

    client = Groq(api_key=api_key, timeout=30.0, max_retries=1)
    last_err: str | None = None
    for model in models:
        try:
            resp = client.chat.completions.create(
                model=model,
                temperature=0.1,
                max_tokens=1600,
                response_format={"type": "json_object"},
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": _VISION_PROMPT},
                            {"type": "image_url", "image_url": {"url": data_uri}},
                        ],
                    }
                ],
            )
            content = resp.choices[0].message.content or ""
            cleaned = _strip_json_fences(content)
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed, model, None
        except Exception as exc:
            last_err = str(exc)
            continue

    return None, "fallback_manual", f"Vision extraction could not read automatically ({last_err or 'unavailable'}). Add medicines manually alongside the photo."


def _apply_safety_checks(conn: sqlite3.Connection, elderly_id: int, medicines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stage 3: Fuzzy duplicate detection (difflib >= 0.80) + dosage sanity flags."""
    existing_rows = conn.execute(
        "SELECT id, medication_name, scheduled_time_label FROM medication_schedules WHERE elderly_id = ? AND is_active = 1",
        (elderly_id,),
    ).fetchall()
    existing_names = [(r["medication_name"], r["scheduled_time_label"]) for r in existing_rows]

    verified: list[dict[str, Any]] = []
    for raw in medicines:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue

        strength = str(raw.get("strength") or "").strip()
        dosage = str(raw.get("dosage") or "").strip()
        full_name_cmp = re.sub(r"\s+", " ", f"{name} {strength}").strip().lower()
        base_name_cmp = name.lower()

        is_dup = False
        matched_name = None
        best_ratio = 0.0
        for ex_name, ex_time in existing_names:
            ex_low = ex_name.lower()
            ex_base = ex_low.split()[0] if ex_low else ""
            ratio_full = difflib.SequenceMatcher(None, full_name_cmp, ex_low).ratio()
            ratio_base = difflib.SequenceMatcher(None, base_name_cmp, ex_base).ratio()
            ratio = max(ratio_full, ratio_base)
            if ratio >= DUP_THRESHOLD and ratio > best_ratio:
                best_ratio = ratio
                is_dup = True
                matched_name = f"{ex_name} ({ex_time})"

        conf = str(raw.get("confidence") or "medium").strip().lower()
        if conf not in {"high", "medium", "low"}:
            conf = "medium"

        flags: list[str] = []
        if not dosage:
            flags.append("Dosage blank — please verify")
        if not raw.get("suggested_times"):
            flags.append("Time missing — review default")

        entry = {
            "name": name,
            "strength": strength,
            "dosage": dosage or "1 dose",
            "frequency_code": str(raw.get("frequency_code") or "").strip().upper(),
            "timing": str(raw.get("timing") or "").strip(),
            "suggested_times": raw.get("suggested_times") if isinstance(raw.get("suggested_times"), list) else [],
            "duration_days": raw.get("duration_days"),
            "notes": str(raw.get("notes") or "").strip(),
            "confidence": conf,
            "uncertainty_note": str(raw.get("uncertainty_note") or "").strip(),
            "is_duplicate": is_dup,
            "matched_existing_name": matched_name,
            "sanity_flags": flags,
        }
        verified.append(_expand_indian_shorthand(entry))
    return verified


@prescription_ocr_bp.post("/api/caregiver/prescription/scan")
@login_required
@role_required("caregiver")
def api_prescription_scan():
    conn = get_db()
    requested_elder = request.form.get("elder_id") or request.form.get("elderly_id") or request.args.get("elder_id")
    eid, err_status, err_msg = get_authorized_elder_id(conn, requested_elder)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please select or register an elder first."}), 400
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden: elder belongs to another family."}), 403

    file_obj = request.files.get("image") or request.files.get("prescription") or request.files.get("file")
    if file_obj is None or not file_obj.filename:
        return jsonify({"ok": False, "error": "Please upload a prescription image (JPG, PNG, or WEBP)."}), 400

    ext = os.path.splitext(file_obj.filename)[1].lower()
    mime = str(file_obj.mimetype or "").lower()
    if ext not in ALLOWED_EXTENSIONS and mime not in ALLOWED_MIMES:
        return jsonify({"ok": False, "error": "Unsupported file type. Use JPG, JPEG, PNG, or WEBP."}), 400

    raw_bytes = file_obj.read()
    if not raw_bytes:
        return jsonify({"ok": False, "error": "Uploaded file is empty."}), 400
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        return jsonify({"ok": False, "error": "Image exceeds 10 MB limit. Please upload a smaller photo."}), 413

    try:
        enhanced_bytes, enhanced_mime, quality = _preprocess_image(raw_bytes)
    except ImportError:
        return jsonify({"ok": False, "error": "Pillow is not installed. Run: pip install pillow"}), 503
    except Exception:
        return jsonify({"ok": False, "error": "Could not read image file. Please try another photo."}), 400

    parsed, model_used, vision_warning = _call_vision_llm(enhanced_bytes, enhanced_mime)

    raw_warning_parts = [w for w in [quality.get("quality_warning"), (parsed or {}).get("quality_warning"), vision_warning] if w]
    combined_warning = " ".join(str(w).strip() for w in raw_warning_parts if str(w).strip()) or None

    raw_meds = (parsed or {}).get("medicines") if isinstance((parsed or {}).get("medicines"), list) else []
    verified_meds = _apply_safety_checks(conn, eid, raw_meds)

    return (
        jsonify(
            {
                "ok": True,
                "elder_id": eid,
                "model_used": model_used,
                "quality": quality,
                "quality_warning": combined_warning,
                "doctor_name": str((parsed or {}).get("doctor_name") or "").strip(),
                "clinic_name": str((parsed or {}).get("clinic_name") or "").strip(),
                "prescription_date": str((parsed or {}).get("prescription_date") or "").strip(),
                "diagnosis_notes": str((parsed or {}).get("diagnosis_notes") or "").strip(),
                "medicines": verified_meds,
            }
        ),
        200,
    )


@prescription_ocr_bp.post("/api/caregiver/prescription/confirm")
@login_required
@role_required("caregiver")
def api_prescription_confirm():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Request body must be valid JSON."}), 400

    conn = get_db()
    requested_elder = payload.get("elder_id") if "elder_id" in payload else payload.get("elderly_id")
    eid, err_status, err_msg = get_authorized_elder_id(conn, requested_elder)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please select or register an elder first."}), 400
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden: elder belongs to another family."}), 403

    items = payload.get("medicines")
    if not isinstance(items, list) or not items:
        return jsonify({"ok": False, "error": "No medicines selected to save."}), 400

    elder = get_elder_by_id(conn, eid) or {"display_name": "Elder"}
    cg_row = get_caregiver_row_for_user(conn, int(session["user_id"]), eid)
    cg_id = int(cg_row["id"]) if cg_row else None
    cg_first = (session.get("name") or "Caregiver").split()[0]
    now_iso = _now_iso()

    inserted: list[dict[str, Any]] = []
    skipped_duplicates: list[str] = []

    try:
        conn.execute("BEGIN")
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or "").strip()
            strength = str(item.get("strength") or "").strip()
            med_name = f"{raw_name} {strength}".strip() if strength and strength.lower() not in raw_name.lower() else raw_name
            if len(med_name) < 2:
                continue
            dosage = str(item.get("dosage") or "").strip() or "1 dose"
            notes = str(item.get("notes") or item.get("timing") or "").strip() or "As prescribed"
            purpose = str(item.get("purpose") or "Rx Scan").strip()

            times_raw = item.get("times") or item.get("suggested_times") or []
            if isinstance(times_raw, str):
                times_list = [t.strip() for t in times_raw.split(",") if t.strip()]
            else:
                times_list = [str(t or "").strip() for t in times_raw if str(t or "").strip()]

            valid_times: list[str] = []
            for t in times_list:
                m = _HHMM_RE.match(t)
                if m:
                    valid_times.append(f"{int(m.group(1)):02d}:{int(m.group(2)):02d}")
            if not valid_times:
                valid_times = ["09:00"]

            for hhmm in dict.fromkeys(valid_times):
                t_label = _fmt_time_label(hhmm)
                exists = conn.execute(
                    "SELECT id FROM medication_schedules WHERE elderly_id = ? AND medication_name = ? AND scheduled_time = ?",
                    (eid, med_name, hhmm),
                ).fetchone()
                if exists:
                    skipped_duplicates.append(f"{med_name} ({t_label})")
                    continue

                cur = conn.execute(
                    """
                    INSERT INTO medication_schedules (
                        elderly_id, approved_by_caregiver_id, medication_name, dosage, purpose,
                        scheduled_time, scheduled_time_label, frequency,
                        instructions, instructions_hi, instructions_hinglish,
                        approval_status, is_active, last_taken_status, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'Daily', ?, ?, ?, 'approved', 1, 'unconfirmed', ?, ?)
                    """,
                    (
                        eid, cg_id, med_name, dosage, purpose,
                        hhmm, t_label,
                        notes, notes, notes,
                        now_iso, now_iso,
                    ),
                )
                inserted.append({"id": int(cur.lastrowid), "name": med_name, "time": t_label})

        if inserted:
            summary_names = ", ".join(dict.fromkeys(x["name"] for x in inserted))
            log_agent_action(
                conn,
                elderly_id=eid,
                agent_name=medication_agent.MED_AGENT_NAME,
                action_type="prescription_ocr_confirmed",
                summary=f"[{elder['display_name']}] {cg_first} added {len(inserted)} dose(s) from Rx scan: {summary_names}.",
                related_table="medication_schedules",
                related_record_id=inserted[0]["id"],
                metadata={"elder_name": elder["display_name"], "inserted_count": len(inserted)},
            )
            notify_elder(
                conn,
                elderly_id=eid,
                notif_type="medicine_added",
                title=f"Prescription updated ({len(inserted)} dose{'s' if len(inserted) != 1 else ''})",
                message=f"Added by {cg_first}: {summary_names}",
                related_table="medication_schedules",
                related_record_id=inserted[0]["id"],
                created_at=now_iso,
            )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Database transaction failed: {exc}"}), 500

    return (
        jsonify(
            {
                "ok": True,
                "inserted_count": len(inserted),
                "inserted": inserted,
                "skipped_duplicates": skipped_duplicates,
                "message": (
                    f"Added {len(inserted)} medicine schedule(s) for {elder['display_name']}."
                    if inserted
                    else "No new doses were added (all selected schedules already exist)."
                ),
            }
        ),
        200,
    )
