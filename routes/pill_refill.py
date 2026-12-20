"""Autonomous Smart Pill Refill & Closed-Loop Voice Alert Blueprint.

Strictly additive endpoints:
- GET  /api/refill/pending?elder_id=<id>  -> polled gently by Elder Voice Companion when idle
- POST /api/refill/request                -> elder says "haan bata do" (notify) or "abhi nahi" (snooze)
- GET  /api/refill/alerts?elder_id=<id>   -> caregiver low-stock & open refill request banner data
- POST /api/refill/stock                  -> caregiver manual + Refill / stock update (add or set)

Also exports safe non-blocking helpers reused by medication_agent & caregiver_voice:
- decrement_stock_on_taken(conn, med_id, elderly_id)
- update_medicine_stock(conn, elderly_id, med_name_hint, quantity, mode, actor_name)

ZERO modifications to saathi_api.py, SOS routes, health_report.py,
prescription_ocr.py, or ESP32 firmware.
"""

from __future__ import annotations

import difflib
import sqlite3
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request, session

from database.db import get_db
from services.audit_logger import log_agent_action
from services.auth_helpers import (
    caregiver_owns_elder,
    derive_friendly_name,
    get_authorized_elder_id,
    get_elder_by_id,
    login_required,
    role_required,
)
from services.notifier import notify_all_caregivers, notify_elder

pill_refill_bp = Blueprint("pill_refill", __name__)
IST = ZoneInfo("Asia/Kolkata")
REFILL_AGENT_NAME = "Smart Pill Refill Agent"


def _now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _get_primary_cg_first(conn: sqlite3.Connection, elderly_id: int) -> str:
    row = conn.execute(
        """
        SELECT u.full_name
        FROM elderly_profiles ep
        LEFT JOIN caregivers c ON c.elderly_id = ep.id AND c.is_primary = 1
        LEFT JOIN users u ON u.id = COALESCE(c.user_id, ep.primary_caregiver_id)
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    if row and row["full_name"]:
        return str(row["full_name"]).split()[0]
    return "caregiver"


def _build_elder_low_stock_prompt(
    friendly_name: str,
    med_name: str,
    stock_count: int,
    cg_first: str,
    lang: str,
) -> str:
    if stock_count <= 0:
        return {
            "english": f"{friendly_name}, your {med_name} is completely finished. Should I let {cg_first} know to send a refill soon?",
            "hindi": f"{friendly_name}, आपकी {med_name} अब बिल्कुल खत्म हो गई है। क्या मैं {cg_first} को बता दूँ कि वो जल्दी भेज दें?",
            "hinglish": f"{friendly_name}, aapki {med_name} ab bilkul khatam ho gayi hai. Kya main {cg_first} ko bata doon ki woh jaldi bhej dein?",
        }.get(lang, f"{friendly_name}, aapki {med_name} ab bilkul khatam ho gayi hai. Kya main {cg_first} ko bata doon ki woh jaldi bhej dein?")
    return {
        "english": f"{friendly_name}, only {stock_count} tablet{'s' if stock_count != 1 else ''} of {med_name} are left. Should I ask {cg_first} to send a refill?",
        "hindi": f"{friendly_name}, आपकी {med_name} सिर्फ {stock_count} गोली बची है। क्या मैं {cg_first} को रिफ़िल भेजने के लिए बता दूँ?",
        "hinglish": f"{friendly_name}, aapki {med_name} sirf {stock_count} goli bachi hai. Kya main {cg_first} ko bata doon refill bhejne ke liye?",
    }.get(lang, f"{friendly_name}, aapki {med_name} sirf {stock_count} goli bachi hai. Kya main {cg_first} ko bata doon refill bhejne ke liye?")


def decrement_stock_on_taken(
    conn: sqlite3.Connection,
    med_id: int,
    elderly_id: int,
) -> dict[str, Any]:
    """Safely decrement stock_count when a dose is marked taken.

    NEVER raises — guarantees the primary `taken` action always succeeds.
    """
    try:
        row = conn.execute(
            """
            SELECT id, medication_name, stock_count,
                   COALESCE(low_stock_threshold, 3) AS low_stock_threshold,
                   COALESCE(refill_alerted, 0) AS refill_alerted
            FROM medication_schedules
            WHERE id = ? AND elderly_id = ? AND is_active = 1
            """,
            (med_id, elderly_id),
        ).fetchone()
        if not row or row["stock_count"] is None:
            return {"updated": False, "reason": "untracked"}

        cur_stock = int(row["stock_count"])
        threshold = int(row["low_stock_threshold"])
        already_alerted = int(row["refill_alerted"])
        if cur_stock <= 0:
            return {"updated": False, "stock_count": 0, "low_stock": True, "already_alerted": bool(already_alerted)}

        new_stock = max(0, cur_stock - 1)
        conn.execute(
            "UPDATE medication_schedules SET stock_count = ?, updated_at = ? WHERE id = ?",
            (new_stock, _now_iso(), med_id),
        )

        triggered = False
        if new_stock <= threshold and already_alerted == 0:
            triggered = True
            med_name = row["medication_name"]
            cg_first = _get_primary_cg_first(conn, elderly_id)
            notify_elder(
                conn,
                elderly_id=elderly_id,
                notif_type="refill_prompt",
                title=f"Low stock: {med_name}",
                message=(
                    f"{med_name} is finished — ask {cg_first} to refill?"
                    if new_stock == 0
                    else f"Only {new_stock} left of {med_name} — ask {cg_first} to refill?"
                ),
                related_table="medication_schedules",
                related_record_id=med_id,
                created_at=_now_iso(),
            )
            log_agent_action(
                conn,
                elderly_id=elderly_id,
                agent_name=REFILL_AGENT_NAME,
                action_type="low_stock_detected",
                summary=f"Low stock detected for {med_name}: {new_stock} remaining (threshold {threshold}).",
                related_table="medication_schedules",
                related_record_id=med_id,
                metadata={"stock_count": new_stock, "threshold": threshold},
            )

        return {
            "updated": True,
            "stock_count": new_stock,
            "low_stock": new_stock <= threshold,
            "alert_triggered": triggered,
        }
    except Exception as exc:
        return {"updated": False, "error": str(exc)}


def update_medicine_stock(
    conn: sqlite3.Connection,
    *,
    elderly_id: int,
    quantity: int,
    mode: str = "add",
    medicine_id: int | None = None,
    medicine_name_hint: str | None = None,
    actor_name: str = "Caregiver",
) -> dict[str, Any]:
    """Update medicine stock (add or set), reset refill_alerted=0 & resolve open requests."""
    if quantity < 0 or quantity > 1000:
        return {"ok": False, "error": "Quantity must be between 0 and 1000 tablets."}

    row = None
    if medicine_id is not None:
        row = conn.execute(
            "SELECT * FROM medication_schedules WHERE id = ? AND elderly_id = ? AND is_active = 1",
            (int(medicine_id), elderly_id),
        ).fetchone()
    else:
        rows = conn.execute(
            "SELECT * FROM medication_schedules WHERE elderly_id = ? AND is_active = 1 ORDER BY id ASC",
            (elderly_id,),
        ).fetchall()
        hint = str(medicine_name_hint or "").strip().lower()
        if not hint:
            return {"ok": False, "error": "Please specify which medicine to restock."}
        best = None
        best_score = 0.0
        for r in rows:
            mlow = str(r["medication_name"]).lower()
            if hint in mlow or mlow in hint:
                best = r
                best_score = 1.0
                break
            score = max(
                difflib.SequenceMatcher(None, hint, mlow).ratio(),
                difflib.SequenceMatcher(None, hint, mlow.split()[0]).ratio(),
            )
            if score > best_score:
                best = r
                best_score = score
        if best is not None and best_score >= 0.55:
            row = best

    if row is None:
        return {"ok": False, "error": f"Could not find medicine '{medicine_name_hint or medicine_id}'."}

    med_id = int(row["id"])
    med_name = row["medication_name"]
    cur_stock = int(row["stock_count"]) if row["stock_count"] is not None else 0
    norm_mode = "set" if str(mode or "add").lower() == "set" else "add"
    new_stock = quantity if norm_mode == "set" else cur_stock + quantity
    now_iso = _now_iso()

    conn.execute(
        """
        UPDATE medication_schedules
        SET stock_count = ?, refill_alerted = 0, last_refill_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (new_stock, now_iso, now_iso, med_id),
    )
    # Resolve any open refill_request or refill_prompt notifications for this medicine
    conn.execute(
        """
        UPDATE notifications
        SET is_read = 1, status = 'read', read_at = ?
        WHERE elderly_id = ? AND related_table = 'medication_schedules' AND related_record_id = ?
          AND notif_type IN ('refill_request', 'refill_prompt') AND is_read = 0
        """,
        (now_iso, elderly_id, med_id),
    )
    elder = get_elder_by_id(conn, elderly_id) or {"display_name": "Elder"}
    log_agent_action(
        conn,
        elderly_id=elderly_id,
        agent_name=REFILL_AGENT_NAME,
        action_type="stock_refilled",
        summary=f"[{elder['display_name']}] {actor_name} updated {med_name} stock ({norm_mode} {quantity}) → {new_stock} left.",
        related_table="medication_schedules",
        related_record_id=med_id,
        metadata={"mode": norm_mode, "quantity": quantity, "new_stock": new_stock},
    )
    notify_elder(
        conn,
        elderly_id=elderly_id,
        notif_type="medicine_updated",
        title=f"Refill received: {med_name}",
        message=f"{actor_name} updated {med_name} stock to {new_stock} tablet(s).",
        related_table="medication_schedules",
        related_record_id=med_id,
        created_at=now_iso,
    )
    conn.commit()
    return {
        "ok": True,
        "medicine_id": med_id,
        "medication_name": med_name,
        "previous_stock": cur_stock,
        "stock_count": new_stock,
        "mode": norm_mode,
        "quantity": quantity,
        "last_refill_at": now_iso,
    }


@pill_refill_bp.get("/api/refill/pending")
@login_required
@role_required("elderly", "caregiver")
def api_refill_pending():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elder_id") or request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": True, "pending": None}), 200

    row = conn.execute(
        """
        SELECT id, medication_name, dosage, stock_count,
               COALESCE(low_stock_threshold, 3) AS low_stock_threshold
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
          AND stock_count IS NOT NULL
          AND stock_count <= COALESCE(low_stock_threshold, 3)
          AND COALESCE(refill_alerted, 0) = 0
        ORDER BY stock_count ASC, id ASC
        LIMIT 1
        """,
        (eid,),
    ).fetchone()
    if row is None:
        return jsonify({"ok": True, "pending": None}), 200

    elder = get_elder_by_id(conn, eid) or {"full_name": session.get("name", "")}
    lang = str(request.args.get("lang") or session.get("language_pref") or "hinglish").strip().lower()
    if lang not in {"english", "hindi", "hinglish"}:
        lang = "hinglish"
    friendly = derive_friendly_name(elder.get("display_name") or elder.get("full_name") or "Ji", lang)
    cg_first = _get_primary_cg_first(conn, eid)
    stock = int(row["stock_count"])
    prompt_text = _build_elder_low_stock_prompt(friendly, row["medication_name"], stock, cg_first, lang)

    return (
        jsonify(
            {
                "ok": True,
                "pending": {
                    "elder_id": eid,
                    "medicine_id": int(row["id"]),
                    "medication_name": row["medication_name"],
                    "dosage": row["dosage"],
                    "stock_count": stock,
                    "low_stock_threshold": int(row["low_stock_threshold"]),
                    "caregiver_name": cg_first,
                    "spoken_prompt": prompt_text,
                    "language": lang,
                },
            }
        ),
        200,
    )


@pill_refill_bp.post("/api/refill/request")
@login_required
@role_required("elderly", "caregiver")
def api_refill_request():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elder_id") or payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Elder not found."}), 404

    med_id = payload.get("medicine_id")
    if med_id is None:
        return jsonify({"ok": False, "error": "medicine_id is required."}), 400
    try:
        med_id = int(med_id)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid medicine_id."}), 400

    row = conn.execute(
        "SELECT id, medication_name, stock_count FROM medication_schedules WHERE id = ? AND elderly_id = ? AND is_active = 1",
        (med_id, eid),
    ).fetchone()
    if row is None:
        return jsonify({"ok": False, "error": "Medicine not found for this elder."}), 404

    action = str(payload.get("action") or "notify").strip().lower()
    lang = str(payload.get("language") or session.get("language_pref") or "hinglish").strip().lower()
    if lang not in {"english", "hindi", "hinglish"}:
        lang = "hinglish"

    elder = get_elder_by_id(conn, eid) or {"display_name": "Elder", "full_name": "Elder"}
    elder_name = elder.get("display_name") or elder.get("full_name") or "Elder"
    cg_first = _get_primary_cg_first(conn, eid)
    med_name = row["medication_name"]
    stock = int(row["stock_count"]) if row["stock_count"] is not None else 0
    now_iso = _now_iso()

    # Mark alerted so elder is never nagged repeatedly for this batch
    conn.execute(
        "UPDATE medication_schedules SET refill_alerted = 1, updated_at = ? WHERE id = ?",
        (now_iso, med_id),
    )

    if action == "snooze":
        log_agent_action(
            conn,
            elderly_id=eid,
            agent_name=REFILL_AGENT_NAME,
            action_type="refill_alert_snoozed",
            summary=f"[{elder_name}] Snoozed low-stock alert for {med_name} ({stock} left).",
            related_table="medication_schedules",
            related_record_id=med_id,
        )
        conn.commit()
        reply = {
            "english": f"Alright, I've noted it for later. Just tell me whenever you'd like me to remind {cg_first}.",
            "hindi": f"ठीक है, मैंने इसे अभी टाल दिया है। जब भी {cg_first} को बताना हो, मुझे कह दीजिएगा।",
            "hinglish": f"Theek hai, abhi ke liye note kar liya hai. Jab bhi {cg_first} ko bolna ho, mujhe bata dijiyega.",
        }[lang]
        return jsonify({"ok": True, "action": "snooze", "reply": reply, "refill_alerted": True}), 200

    # High-priority refill request notification to ALL approved caregivers
    custom_msg = str(payload.get("message") or "").strip()
    body = custom_msg or f"{elder_name} requested refill: {med_name} ({stock} left)."
    notify_all_caregivers(
        conn,
        elderly_id=eid,
        notification_type="medication_reminder",
        notif_type="refill_request",
        title=f"Refill needed: {med_name} ({stock} left)",
        message=body,
        priority="high",
        related_table="medication_schedules",
        related_record_id=med_id,
        created_at=now_iso,
    )
    log_agent_action(
        conn,
        elderly_id=eid,
        agent_name=REFILL_AGENT_NAME,
        action_type="refill_requested",
        summary=f"[{elder_name}] Requested refill for {med_name} ({stock} left) — notified caregivers.",
        related_table="medication_schedules",
        related_record_id=med_id,
        metadata={"stock_count": stock, "channel": "in_app", "sms_whatsapp_hook": "optional_not_configured"},
        status="escalated",
    )
    conn.commit()

    reply = {
        "english": f"Of course! I've sent a message to {cg_first} to send your {med_name} refill soon.",
        "hindi": f"जी बिल्कुल, मैंने {cg_first} को संदेश भेज दिया है कि आपकी {med_name} जल्दी भेज दें।",
        "hinglish": f"Ji bilkul, maine {cg_first} ko message bhej diya hai ki aapki {med_name} jaldi bhej dein.",
    }[lang]
    return (
        jsonify(
            {
                "ok": True,
                "action": "notify",
                "medicine_id": med_id,
                "medication_name": med_name,
                "stock_count": stock,
                "caregiver_name": cg_first,
                "reply": reply,
                "refill_alerted": True,
            }
        ),
        200,
    )


@pill_refill_bp.get("/api/refill/alerts")
@login_required
@role_required("caregiver")
def api_refill_alerts():
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, request.args.get("elder_id") or request.args.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": True, "low_stock": [], "requests": []}), 200

    low_rows = conn.execute(
        """
        SELECT id, medication_name, dosage, stock_count,
               COALESCE(low_stock_threshold, 3) AS low_stock_threshold,
               COALESCE(refill_alerted, 0) AS refill_alerted,
               last_refill_at
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1
          AND stock_count IS NOT NULL
          AND stock_count <= COALESCE(low_stock_threshold, 3)
        ORDER BY stock_count ASC, id ASC
        """,
        (eid,),
    ).fetchall()

    req_rows = conn.execute(
        """
        SELECT id, title, message, related_record_id AS medicine_id, created_at
        FROM notifications
        WHERE elderly_id = ? AND COALESCE(recipient_role, 'caregiver') = 'caregiver'
          AND notif_type = 'refill_request' AND is_read = 0
        ORDER BY id DESC LIMIT 10
        """,
        (eid,),
    ).fetchall()

    return (
        jsonify(
            {
                "ok": True,
                "elder_id": eid,
                "low_stock": [dict(r) for r in low_rows],
                "requests": [dict(r) for r in req_rows],
            }
        ),
        200,
    )


@pill_refill_bp.post("/api/refill/stock")
@login_required
@role_required("caregiver")
def api_refill_update_stock():
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    eid, err_status, err_msg = get_authorized_elder_id(conn, payload.get("elder_id") or payload.get("elderly_id"))
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please select an elder first."}), 400
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden: elder belongs to another family."}), 403

    try:
        qty = int(payload.get("quantity"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Valid integer quantity is required."}), 400

    res = update_medicine_stock(
        conn,
        elderly_id=eid,
        quantity=qty,
        mode=str(payload.get("mode") or "add"),
        medicine_id=payload.get("medicine_id"),
        medicine_name_hint=payload.get("medicine_name"),
        actor_name=(session.get("name") or "Caregiver").split()[0],
    )
    if not res.get("ok"):
        return jsonify(res), 400
    res["message"] = f"Updated {res['medication_name']} stock to {res['stock_count']} tablet(s)."
    return jsonify(res), 200
