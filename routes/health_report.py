"""Feature 1 — Executive, Analytics-Rich Clinical PDF Health Report Blueprint.

Endpoint:
  GET /api/caregiver/report/pdf?elder_id=<id>&days=30

Strictly read-only parameterized SQLite queries.
Generates crisp 300-DPI matplotlib charts + ReportLab Platypus A4 PDF strictly
in memory via io.BytesIO() — zero temporary files left on disk.

ZERO modifications to talk.js, caregiver_voice.js, saathi_api.py, SOS,
DB schemas, or auth helpers.
"""

from __future__ import annotations

import io
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, jsonify, request, session

from database.db import get_db
from services.auth_helpers import (
    caregiver_owns_elder,
    get_authorized_elder_id,
    login_required,
    role_required,
)

health_report_bp = Blueprint("health_report", __name__)
IST = ZoneInfo("Asia/Kolkata")
BASE_DIR = Path(__file__).resolve().parent.parent

# Official APNATVA Brand System
HEX_NAVY = "#0F172A"
HEX_ROYAL = "#2563EB"
HEX_CORAL = "#F43F5E"
HEX_EMERALD = "#10B981"
HEX_AMBER = "#F59E0B"
HEX_SURFACE = "#F8FAFC"
HEX_BORDER = "#E2E8F0"
HEX_MUTED = "#64748B"


def _find_logo_path() -> Path | None:
    """Look for official logo (apnatva_logo.png first, then existing apnatva-logo.png)."""
    for fname in ("apnatva_logo.png", "apnatva-logo.png"):
        candidate = BASE_DIR / "static" / "img" / fname
        if candidate.is_file():
            return candidate
    return None


def _adherence_color(pct: float | None) -> str:
    if pct is None:
        return HEX_MUTED
    if pct >= 85.0:
        return HEX_EMERALD
    if pct >= 60.0:
        return HEX_AMBER
    return HEX_CORAL


def _parse_hhmm_hour(raw: str | None) -> int:
    text = str(raw or "").strip()
    try:
        return int(text.split(":")[0]) % 24
    except (ValueError, IndexError):
        return 8


def _time_slot_label(hhmm: str | None) -> str:
    hr = _parse_hhmm_hour(hhmm)
    if 5 <= hr < 12:
        return "Morning"
    if 12 <= hr < 17:
        return "Afternoon"
    if 17 <= hr < 21:
        return "Evening"
    return "Night"


def _safe_date_str(raw: str | None) -> str | None:
    if not raw:
        return None
    text = str(raw).strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    return None


def _fmt_ist_date(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(IST)
        return dt.strftime("%d %b %Y")
    except ValueError:
        return str(iso_str)[:10]


def _fmt_ist_time(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(IST)
        return dt.strftime("%I:%M %p")
    except ValueError:
        return str(iso_str)[11:16] or "—"


def _collect_report_data(conn: sqlite3.Connection, elderly_id: int, days: int) -> dict[str, Any]:
    now_ist = datetime.now(IST)
    end_date = now_ist.date()
    start_date = end_date - timedelta(days=days - 1)
    start_iso = start_date.isoformat()
    end_iso = end_date.isoformat()

    elder_row = conn.execute(
        """
        SELECT ep.*, u.full_name, u.login_code, u.phone AS elder_phone, u.language_pref
        FROM elderly_profiles ep
        JOIN users u ON u.id = ep.user_id
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    elder = dict(elder_row) if elder_row else {"id": elderly_id, "full_name": "Elder", "login_code": f"ELD-{elderly_id}"}

    cg_row = conn.execute(
        """
        SELECT u.full_name, u.phone, u.email, COALESCE(c.relationship, 'Primary Caregiver') AS relationship
        FROM elderly_profiles ep
        LEFT JOIN caregivers c ON c.elderly_id = ep.id AND c.is_primary = 1
        LEFT JOIN users u ON u.id = COALESCE(c.user_id, ep.primary_caregiver_id)
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    caregiver = dict(cg_row) if cg_row else {"full_name": "Not assigned", "phone": "—", "relationship": "—"}

    med_rows = conn.execute(
        """
        SELECT id, medication_name, dosage, purpose, scheduled_time, scheduled_time_label,
               instructions, approval_status, last_taken_status, last_taken_at
        FROM medication_schedules
        WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
        ORDER BY scheduled_time ASC, id ASC
        """,
        (elderly_id,),
    ).fetchall()
    meds = [dict(r) for r in med_rows]

    # Collect reminder_events within reporting window (read-only)
    rem_rows = conn.execute(
        """
        SELECT id, item_type, item_id, item_title, item_meta, due_date, scheduled_time,
               stage, status, escalated_at, created_at
        FROM reminder_events
        WHERE elderly_id = ? AND item_type = 'medicine' AND due_date BETWEEN ? AND ?
        ORDER BY due_date ASC, scheduled_time ASC, id ASC
        """,
        (elderly_id, start_iso, end_iso),
    ).fetchall()
    rem_events = [dict(r) for r in rem_rows]

    # Collect medicine activity logs within window to supplement today's live status
    log_rows = conn.execute(
        """
        SELECT action_type, related_record_id, summary, metadata_json, status, created_at
        FROM agent_activity_logs
        WHERE elderly_id = ? AND related_table = 'medication_schedules'
          AND substr(created_at, 1, 10) BETWEEN ? AND ?
        ORDER BY created_at ASC, id ASC
        """,
        (elderly_id, start_iso, end_iso),
    ).fetchall()

    # Build day-by-day & med-by-med outcome maps: (med_id, due_date) -> 'taken' | 'missed' | 'pending'
    outcomes: dict[tuple[int, str], str] = {}
    for ev in rem_events:
        key = (int(ev["item_id"]), str(ev["due_date"]))
        st = str(ev["status"] or "").lower()
        if st in ("confirmed", "resolved_by_caregiver"):
            outcomes[key] = "taken"
        elif st in ("skipped", "missed") or str(ev["stage"] or "") == "escalated_caregiver":
            outcomes[key] = "missed"
        else:
            outcomes.setdefault(key, "pending")

    for lg in log_rows:
        rec_id = lg["related_record_id"]
        d_str = _safe_date_str(lg["created_at"])
        if not rec_id or not d_str:
            continue
        act = str(lg["action_type"] or "").lower()
        key = (int(rec_id), d_str)
        if "confirm" in act or "taken" in act:
            outcomes[key] = "taken"
        elif "skip" in act or "miss" in act:
            outcomes[key] = "missed"

    # Always reflect today's exact live medication_schedules status
    for m in meds:
        key = (int(m["id"]), end_iso)
        st = m["last_taken_status"]
        if st == "confirmed":
            outcomes[key] = "taken"
        elif st == "skipped":
            outcomes[key] = "missed"
        else:
            outcomes.setdefault(key, "pending")

    # Build daily series
    date_list: list[date] = [start_date + timedelta(days=i) for i in range(days)]
    daily_stats: list[dict[str, Any]] = []
    med_stats_map: dict[int, dict[str, Any]] = {
        int(m["id"]): {
            "id": int(m["id"]),
            "name": m["medication_name"],
            "dosage": m["dosage"] or "",
            "time_label": m["scheduled_time_label"] or m["scheduled_time"],
            "scheduled_time": m["scheduled_time"],
            "slot": _time_slot_label(m["scheduled_time"]),
            "taken": 0,
            "missed": 0,
            "pending": 0,
        }
        for m in meds
    }
    slot_stats: dict[str, dict[str, int]] = {
        "Morning": {"taken": 0, "missed": 0, "pending": 0},
        "Afternoon": {"taken": 0, "missed": 0, "pending": 0},
        "Evening": {"taken": 0, "missed": 0, "pending": 0},
        "Night": {"taken": 0, "missed": 0, "pending": 0},
    }

    total_taken = 0
    total_missed = 0
    total_pending = 0
    longest_streak = 0
    cur_streak = 0
    consec_missed = 0
    max_consec_missed = 0

    for d in date_list:
        ds = d.isoformat()
        day_taken = 0
        day_missed = 0
        day_pending = 0
        for (mid, ev_date), outcome in outcomes.items():
            if ev_date != ds:
                continue
            if outcome == "taken":
                day_taken += 1
                total_taken += 1
            elif outcome == "missed":
                day_missed += 1
                total_missed += 1
            else:
                day_pending += 1
                total_pending += 1
            if mid in med_stats_map:
                med_stats_map[mid][outcome] += 1
                slot_stats[med_stats_map[mid]["slot"]][outcome] += 1

        denom = day_taken + day_missed
        pct = round((day_taken / denom) * 100.0, 1) if denom > 0 else None
        if denom > 0 and day_missed == 0:
            cur_streak += 1
            longest_streak = max(longest_streak, cur_streak)
            consec_missed = 0
        elif day_missed > 0:
            cur_streak = 0
            consec_missed += 1
            max_consec_missed = max(max_consec_missed, consec_missed)

        daily_stats.append(
            {
                "date": ds,
                "label": d.strftime("%d %b"),
                "taken": day_taken,
                "missed": day_missed,
                "pending": day_pending,
                "adherence_pct": pct,
            }
        )

    med_rows_summary: list[dict[str, Any]] = []
    for ms in med_stats_map.values():
        denom = ms["taken"] + ms["missed"]
        ms["total_eval"] = denom
        ms["adherence_pct"] = round((ms["taken"] / denom) * 100.0, 1) if denom > 0 else None
        med_rows_summary.append(ms)

    denom_all = total_taken + total_missed
    overall_pct = round((total_taken / denom_all) * 100.0, 1) if denom_all > 0 else None

    # Tasks & Appointments
    tasks = [
        dict(r)
        for r in conn.execute(
            """
            SELECT title, due_at, status, priority
            FROM tasks
            WHERE elderly_id = ? AND status != 'cancelled'
            ORDER BY due_at DESC, id DESC
            LIMIT 12
            """,
            (elderly_id,),
        ).fetchall()
    ]
    appointments = [
        dict(r)
        for r in conn.execute(
            """
            SELECT doctor_name, specialty, clinic_name, appointment_at, status
            FROM appointments
            WHERE elderly_id = ? AND status != 'cancelled'
            ORDER BY appointment_at DESC, id DESC
            LIMIT 10
            """,
            (elderly_id,),
        ).fetchall()
    ]

    # SOS / Priority Alerts in window
    sos_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, alert_type, severity, message, status, triggered_at, resolved_at, resolution_notes
            FROM emergency_alerts
            WHERE elderly_id = ? AND substr(triggered_at, 1, 10) BETWEEN ? AND ?
            ORDER BY triggered_at DESC, id DESC
            """,
            (elderly_id, start_iso, end_iso),
        ).fetchall()
    ]

    # Chronological Exceptions Log (Missed Doses + SOS)
    exceptions: list[dict[str, str]] = []
    for ev in rem_events:
        st = str(ev["status"] or "").lower()
        if st in ("missed", "skipped") or str(ev["stage"] or "") == "escalated_caregiver":
            exceptions.append(
                {
                    "sort_key": f"{ev['due_date']}T{ev['scheduled_time'] or '00:00'}",
                    "date": _fmt_ist_date(ev["due_date"]),
                    "time": ev["scheduled_time"] or "—",
                    "type": "Missed Dose",
                    "details": f"{ev['item_title']} ({ev['item_meta'] or 'Dose'})",
                    "status": st.replace("_", " ").title(),
                }
            )
    for al in sos_rows:
        exceptions.append(
            {
                "sort_key": str(al["triggered_at"] or ""),
                "date": _fmt_ist_date(al["triggered_at"]),
                "time": _fmt_ist_time(al["triggered_at"]),
                "type": "SOS Alert",
                "details": str(al["message"] or al["alert_type"] or "Emergency SOS"),
                "status": str(al["status"] or "active").replace("_", " ").title(),
            }
        )
    exceptions.sort(key=lambda x: x["sort_key"], reverse=True)

    # Auto-generated non-hallucinated clinical insights strictly from SQL data
    insights: list[str] = []
    if denom_all == 0:
        insights.append(
            f"No completed or missed dose outcomes were recorded during this {days}-day window. "
            f"There are currently {len(meds)} active approved medication(s) scheduled."
        )
    else:
        insights.append(
            f"Overall adherence across {denom_all} evaluated dose(s) is {overall_pct:.1f}% "
            f"({total_taken} taken, {total_missed} missed, {total_pending} currently pending)."
        )
        scored_meds = [m for m in med_rows_summary if m["adherence_pct"] is not None]
        if scored_meds:
            best = max(scored_meds, key=lambda m: (m["adherence_pct"], m["taken"]))
            worst = min(scored_meds, key=lambda m: (m["adherence_pct"], -m["missed"]))
            insights.append(
                f"Highest adherence medicine: {best['name']} ({best['adherence_pct']:.1f}%). "
                + (
                    f"Lowest adherence medicine: {worst['name']} ({worst['adherence_pct']:.1f}%, {worst['missed']} missed)."
                    if worst["id"] != best["id"]
                    else "All scored medicines are currently performing equally."
                )
            )
        worst_slot = max(slot_stats.items(), key=lambda kv: kv[1]["missed"])
        if worst_slot[1]["missed"] > 0:
            insights.append(
                f"Highest-miss time window: {worst_slot[0]} ({worst_slot[1]['missed']} missed dose(s)). "
                "Consider verifying meal/sleep alignment during this window."
            )
        if longest_streak > 0:
            insights.append(f"Longest miss-free adherence streak in this window: {longest_streak} day(s).")
        if max_consec_missed >= 2:
            insights.append(
                f"Clinical warning: {max_consec_missed} consecutive day(s) included at least one missed dose."
            )

    if sos_rows:
        active_cnt = sum(1 for s in sos_rows if s["status"] in ("active", "acknowledged"))
        insights.append(
            f"Emergency alerts recorded: {len(sos_rows)} total ({active_cnt} currently active/acknowledged)."
        )

    return {
        "elder": elder,
        "caregiver": caregiver,
        "days": days,
        "generated_at_ist": now_ist,
        "period_start": start_date.strftime("%d %b %Y"),
        "period_end": end_date.strftime("%d %b %Y"),
        "report_id": f"APV-RPT-{now_ist.strftime('%Y%m%d')}-{elder.get('login_code') or elderly_id}",
        "meds": meds,
        "med_rows": med_rows_summary,
        "daily_stats": daily_stats,
        "slot_stats": slot_stats,
        "totals": {
            "active_meds": len(meds),
            "taken": total_taken,
            "missed": total_missed,
            "pending": total_pending,
            "scheduled": total_taken + total_missed + total_pending,
            "adherence_pct": overall_pct,
            "sos_count": len(sos_rows),
        },
        "insights": insights[:5],
        "tasks": tasks,
        "appointments": appointments,
        "exceptions": exceptions[:30],
    }


def _build_trend_chart(daily_stats: list[dict[str, Any]]) -> io.BytesIO:
    """Chart 1: Daily Adherence Trend Line (300 DPI PNG in memory)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(7.2, 2.55), dpi=300)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    xs = list(range(len(daily_stats)))
    ys = [d["adherence_pct"] for d in daily_stats]
    labels = [d["label"] for d in daily_stats]

    valid_x = [i for i, v in enumerate(ys) if v is not None]
    valid_y = [ys[i] for i in valid_x]

    ax.axhline(80, color=HEX_EMERALD, linestyle="--", linewidth=0.9, alpha=0.75, label="80% Target")
    if valid_x:
        ax.plot(valid_x, valid_y, color=HEX_ROYAL, linewidth=2.0, zorder=3, label="Adherence %")
        ax.fill_between(valid_x, valid_y, 0, color=HEX_ROYAL, alpha=0.09, zorder=2)
        miss_x = [i for i in valid_x if daily_stats[i]["missed"] > 0]
        miss_y = [ys[i] for i in miss_x]
        if miss_x:
            ax.scatter(miss_x, miss_y, color=HEX_CORAL, s=26, zorder=4, label="Missed dose day")
    else:
        ax.text(
            0.5,
            0.5,
            "No dose outcomes recorded in this period",
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize=9.5,
            color=HEX_MUTED,
        )

    ax.set_ylim(-4, 108)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_yticklabels(["0%", "25%", "50%", "75%", "100%"], fontsize=7.5, color=HEX_MUTED)
    step = max(1, len(labels) // 7)
    ticks = list(range(0, len(labels), step))
    ax.set_xticks(ticks)
    ax.set_xticklabels([labels[i] for i in ticks], fontsize=7.2, color=HEX_MUTED)
    ax.grid(axis="y", color=HEX_BORDER, linewidth=0.7)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_visible(False)
    ax.spines["bottom"].set_color(HEX_BORDER)
    ax.tick_params(axis="both", length=0, pad=5)
    ax.set_title("Daily Medication Adherence Trend", fontsize=9.5, fontweight="bold", color=HEX_NAVY, loc="left", pad=8)
    if valid_x:
        ax.legend(frameon=False, fontsize=7, loc="lower right", ncol=3)

    buf = io.BytesIO()
    plt.tight_layout(pad=0.6)
    fig.savefig(buf, format="png", dpi=300)
    plt.close(fig)
    buf.seek(0)
    return buf


def _build_med_bar_chart(med_rows: list[dict[str, Any]]) -> io.BytesIO:
    """Chart 2: Medicine-Wise Horizontal Stacked Bar Chart (Taken vs Missed %)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(3.55, 2.45), dpi=300)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    display = med_rows[:7]
    if not display or all(m["total_eval"] == 0 for m in display):
        ax.text(0.5, 0.5, "No medicine\nlogs yet", ha="center", va="center", fontsize=8.5, color=HEX_MUTED, transform=ax.transAxes)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
    else:
        names = [m["name"][:18] for m in display][::-1]
        taken_pcts = [round((m["taken"] / m["total_eval"]) * 100.0, 1) if m["total_eval"] else 0.0 for m in display][::-1]
        missed_pcts = [round((m["missed"] / m["total_eval"]) * 100.0, 1) if m["total_eval"] else 0.0 for m in display][::-1]
        ys = list(range(len(names)))
        ax.barh(ys, taken_pcts, color=HEX_EMERALD, height=0.55, label="Taken %")
        ax.barh(ys, missed_pcts, left=taken_pcts, color=HEX_CORAL, height=0.55, label="Missed %")
        ax.set_yticks(ys)
        ax.set_yticklabels(names, fontsize=7.0, color=HEX_NAVY)
        ax.set_xlim(0, 100)
        ax.set_xticks([0, 50, 100])
        ax.set_xticklabels(["0%", "50%", "100%"], fontsize=6.8, color=HEX_MUTED)
        ax.grid(axis="x", color=HEX_BORDER, linewidth=0.6)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color(HEX_BORDER)
        ax.spines["bottom"].set_color(HEX_BORDER)
        ax.tick_params(axis="both", length=0, pad=4)
        ax.legend(frameon=False, fontsize=6.6, loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=2)

    ax.set_title("Medicine-Wise Adherence", fontsize=8.8, fontweight="bold", color=HEX_NAVY, loc="left", pad=8)
    buf = io.BytesIO()
    plt.tight_layout(pad=0.6)
    fig.savefig(buf, format="png", dpi=300)
    plt.close(fig)
    buf.seek(0)
    return buf


def _build_slot_chart(slot_stats: dict[str, dict[str, int]]) -> io.BytesIO:
    """Chart 3: Time-of-Day Slot Adherence."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(3.55, 2.45), dpi=300)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    order = ["Morning", "Afternoon", "Evening", "Night"]
    vals = []
    colors = []
    has_any = False
    for k in order:
        t = slot_stats[k]["taken"]
        m = slot_stats[k]["missed"]
        denom = t + m
        if denom > 0:
            has_any = True
            p = round((t / denom) * 100.0, 1)
        else:
            p = 0.0
        vals.append(p)
        colors.append(_adherence_color(p if denom > 0 else None))

    if not has_any:
        ax.text(0.5, 0.5, "No time-slot\nlogs yet", ha="center", va="center", fontsize=8.5, color=HEX_MUTED, transform=ax.transAxes)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
    else:
        xs = list(range(len(order)))
        bars = ax.bar(xs, vals, color=colors, width=0.55)
        for bar, v in zip(bars, vals):
            if v > 0:
                ax.text(bar.get_x() + bar.get_width() / 2, v + 3, f"{v:.0f}%", ha="center", va="bottom", fontsize=6.7, color=HEX_NAVY, fontweight="bold")
        ax.set_xticks(xs)
        ax.set_xticklabels(order, fontsize=7.0, color=HEX_NAVY)
        ax.set_ylim(0, 114)
        ax.set_yticks([0, 50, 100])
        ax.set_yticklabels(["0%", "50%", "100%"], fontsize=6.8, color=HEX_MUTED)
        ax.grid(axis="y", color=HEX_BORDER, linewidth=0.6)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_visible(False)
        ax.spines["bottom"].set_color(HEX_BORDER)
        ax.tick_params(axis="both", length=0, pad=4)

    ax.set_title("Time-of-Day Slot Adherence", fontsize=8.8, fontweight="bold", color=HEX_NAVY, loc="left", pad=8)
    buf = io.BytesIO()
    plt.tight_layout(pad=0.6)
    fig.savefig(buf, format="png", dpi=300)
    plt.close(fig)
    buf.seek(0)
    return buf


def _render_pdf_bytes(data: dict[str, Any]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import (
        HRFlowable,
        Image as RLImage,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    page_w, page_h = A4
    margin_x = 15 * mm
    content_w = page_w - 2 * margin_x
    logo_path = _find_logo_path()

    c_navy = colors.HexColor(HEX_NAVY)
    c_royal = colors.HexColor(HEX_ROYAL)
    c_coral = colors.HexColor(HEX_CORAL)
    c_emerald = colors.HexColor(HEX_EMERALD)
    c_amber = colors.HexColor(HEX_AMBER)
    c_surface = colors.HexColor(HEX_SURFACE)
    c_border = colors.HexColor(HEX_BORDER)
    c_muted = colors.HexColor(HEX_MUTED)

    class NumberedCanvas(rl_canvas.Canvas):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._saved_page_states: list[dict[str, Any]] = []

        def showPage(self) -> None:
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_chrome(total)
                super().showPage()
            super().save()

        def _draw_chrome(self, total_pages: int) -> None:
            self.saveState()
            # Top thin dual-accent bar (Navy + Coral)
            self.setFillColor(c_navy)
            self.rect(0, page_h - 4.5 * mm, page_w * 0.78, 4.5 * mm, fill=1, stroke=0)
            self.setFillColor(c_coral)
            self.rect(page_w * 0.78, page_h - 4.5 * mm, page_w * 0.22, 4.5 * mm, fill=1, stroke=0)

            # Subtle page header rule on pages 2+
            if self._pageNumber > 1:
                self.setStrokeColor(c_border)
                self.setLineWidth(0.6)
                self.line(margin_x, page_h - 14 * mm, page_w - margin_x, page_h - 14 * mm)
                self.setFont("Helvetica-Bold", 7.5)
                self.setFillColor(c_navy)
                self.drawString(margin_x, page_h - 12 * mm, "APNATVA · Clinical Care & Adherence Report")
                self.setFont("Helvetica", 7.5)
                self.setFillColor(c_muted)
                self.drawRightString(page_w - margin_x, page_h - 12 * mm, data["report_id"])

            # Footer rule & disclaimer on EVERY page
            self.setStrokeColor(c_border)
            self.setLineWidth(0.6)
            self.line(margin_x, 14 * mm, page_w - margin_x, 14 * mm)
            self.setFont("Helvetica", 6.8)
            self.setFillColor(c_muted)
            self.drawString(
                margin_x,
                10 * mm,
                "APNATVA Care Intelligence · Clinical summary generated from caregiver & SAATHI logs. Review alongside original prescriptions.",
            )
            self.setFont("Helvetica-Bold", 7.2)
            self.setFillColor(c_navy)
            self.drawRightString(page_w - margin_x, 10 * mm, f"Page {self._pageNumber} of {total_pages}")
            self.restoreState()

    styles = getSampleStyleSheet()
    s_title = ParagraphStyle("apvTitle", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=14, leading=17, textColor=c_navy, alignment=2)
    s_meta = ParagraphStyle("apvMeta", parent=styles["Normal"], fontName="Helvetica", fontSize=7.8, leading=11, textColor=c_muted, alignment=2)
    s_wordmark = ParagraphStyle("apvWM", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=20, leading=22, textColor=c_navy)
    s_h2 = ParagraphStyle("apvH2", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=10.5, leading=14, textColor=c_navy, spaceBefore=6, spaceAfter=4)
    s_lbl = ParagraphStyle("apvLbl", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=6.8, leading=9, textColor=c_muted)
    s_val = ParagraphStyle("apvVal", parent=styles["Normal"], fontName="Helvetica", fontSize=8.5, leading=11.5, textColor=c_navy)
    s_val_b = ParagraphStyle("apvValB", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8.5, leading=11.5, textColor=c_navy)
    s_body = ParagraphStyle("apvBody", parent=styles["Normal"], fontName="Helvetica", fontSize=8.2, leading=12, textColor=c_navy)
    s_small = ParagraphStyle("apvSmall", parent=styles["Normal"], fontName="Helvetica", fontSize=7.6, leading=10.5, textColor=c_navy)

    story: list[Any] = []

    # ---- PAGE 1: Executive Summary & Trend ----
    if logo_path is not None:
        from PIL import Image as PILImage

        with PILImage.open(logo_path) as pim:
            lw, lh = pim.size
        target_h = 10.5 * mm
        target_w = target_h * (lw / max(lh, 1))
        logo_flowable: Any = RLImage(str(logo_path), width=target_w, height=target_h)
    else:
        logo_flowable = Paragraph("APNATVA", s_wordmark)

    header_tbl = Table(
        [
            [
                logo_flowable,
                Paragraph(
                    f"<b>CLINICAL CARE &amp; ADHERENCE REPORT</b><br/>"
                    f"<font size='7.5' color='{HEX_MUTED}'>Report ID: {data['report_id']}  ·  "
                    f"Generated: {data['generated_at_ist'].strftime('%d %b %Y, %I:%M %p IST')}</font>",
                    s_title,
                ),
            ]
        ],
        colWidths=[content_w * 0.42, content_w * 0.58],
    )
    header_tbl.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(header_tbl)
    story.append(HRFlowable(width="100%", thickness=1, color=c_border, spaceBefore=2, spaceAfter=8))

    # Elder Profile 2-column Card
    el = data["elder"]
    cg = data["caregiver"]
    age_txt = f"{el.get('age')} yrs" if el.get("age") else "Not specified"
    bg_txt = el.get("blood_group") or "—"
    profile_rows = [
        [
            Paragraph(f"<font color='{HEX_MUTED}' size='6.5'><b>PATIENT FULL NAME</b></font><br/><b>{el.get('full_name') or '—'}</b>", s_val),
            Paragraph(f"<font color='{HEX_MUTED}' size='6.5'><b>PRIMARY CAREGIVER</b></font><br/><b>{cg.get('full_name') or '—'}</b> ({cg.get('relationship') or '—'})", s_val),
        ],
        [
            Paragraph(f"<font color='{HEX_MUTED}' size='6.5'><b>ELDER CODE  ·  AGE  ·  BLOOD GROUP</b></font><br/>{el.get('login_code') or '—'}  ·  {age_txt}  ·  {bg_txt}", s_val),
            Paragraph(f"<font color='{HEX_MUTED}' size='6.5'><b>EMERGENCY / CAREGIVER CONTACT</b></font><br/>{el.get('emergency_contact_phone') or cg.get('phone') or '—'}", s_val),
        ],
        [
            Paragraph(f"<font color='{HEX_MUTED}' size='6.5'><b>REPORTING PERIOD</b></font><br/>{data['period_start']} – {data['period_end']} ({data['days']} Days)", s_val),
            Paragraph(f"<font color='{HEX_MUTED}' size='6.5'><b>ACTIVE APPROVED MEDICATIONS</b></font><br/>{data['totals']['active_meds']} medicine(s)", s_val),
        ],
    ]
    profile_tbl = Table(profile_rows, colWidths=[content_w * 0.5, content_w * 0.5])
    profile_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), c_surface),
                ("BOX", (0, 0), (-1, -1), 0.75, c_border),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, c_border),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(profile_tbl)
    story.append(Spacer(1, 9))

    # 4 KPI Cards Row
    tot = data["totals"]
    adh_pct = tot["adherence_pct"]
    adh_hex = _adherence_color(adh_pct)
    adh_str = f"{adh_pct:.1f}%" if adh_pct is not None else "N/A"
    miss_hex = HEX_CORAL if tot["missed"] > 0 else HEX_NAVY
    sos_hex = HEX_CORAL if tot["sos_count"] > 0 else HEX_NAVY

    def kpi_cell(label: str, value: str, hex_col: str, sub: str) -> Paragraph:
        return Paragraph(
            f"<font size='6.5' color='{HEX_MUTED}'><b>{label}</b></font><br/>"
            f"<font size='18' color='{hex_col}'><b>{value}</b></font><br/>"
            f"<font size='6.8' color='{HEX_MUTED}'>{sub}</font>",
            ParagraphStyle("kpi", parent=styles["Normal"], alignment=1, leading=16),
        )

    kpi_tbl = Table(
        [
            [
                kpi_cell("OVERALL ADHERENCE", adh_str, adh_hex, f"{data['days']}-day window"),
                kpi_cell("TAKEN / SCHEDULED", f"{tot['taken']} / {tot['scheduled']}", HEX_ROYAL, "Approved doses"),
                kpi_cell("MISSED DOSES", str(tot["missed"]), miss_hex, "Skipped or escalated"),
                kpi_cell("SOS / PRIORITY ALERTS", str(tot["sos_count"]), sos_hex, "Recorded events"),
            ]
        ],
        colWidths=[content_w / 4] * 4,
    )
    kpi_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                ("BOX", (0, 0), (-1, -1), 0.75, c_border),
                ("INNERGRID", (0, 0), (-1, -1), 0.6, c_border),
                ("LINEABOVE", (0, 0), (0, 0), 2.5, colors.HexColor(adh_hex)),
                ("LINEABOVE", (1, 0), (1, 0), 2.5, c_royal),
                ("LINEABOVE", (2, 0), (2, 0), 2.5, colors.HexColor(miss_hex)),
                ("LINEABOVE", (3, 0), (3, 0), 2.5, colors.HexColor(sos_hex)),
                ("TOPPADDING", (0, 0), (-1, -1), 9),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    story.append(kpi_tbl)
    story.append(Spacer(1, 10))

    # Chart 1: Trend Line
    trend_buf = _build_trend_chart(data["daily_stats"])
    story.append(RLImage(trend_buf, width=content_w, height=content_w * (2.55 / 7.2)))
    story.append(Spacer(1, 8))

    # Clinical Insights Box
    story.append(Paragraph("Auto-Generated Clinical Insights", s_h2))
    insight_lines = "<br/>".join(f"•  {line}" for line in data["insights"])
    ins_tbl = Table([[Paragraph(insight_lines, s_body)]], colWidths=[content_w])
    ins_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), c_surface),
                ("BOX", (0, 0), (-1, -1), 0.75, c_border),
                ("LINEBEFORE", (0, 0), (0, -1), 3.0, c_royal),
                ("LEFTPADDING", (0, 0), (-1, -1), 11),
                ("RIGHTPADDING", (0, 0), (-1, -1), 11),
                ("TOPPADDING", (0, 0), (-1, -1), 9),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
            ]
        )
    )
    story.append(ins_tbl)

    # ---- PAGE 2: Deep Analytics & Medication Schedule ----
    story.append(PageBreak())
    story.append(Paragraph("Deep Analytics &amp; Medication Schedule", s_h2))
    story.append(Spacer(1, 4))

    bar_buf = _build_med_bar_chart(data["med_rows"])
    slot_buf = _build_slot_chart(data["slot_stats"])
    half_w = (content_w - 6 * mm) / 2
    charts_tbl = Table(
        [[RLImage(bar_buf, width=half_w, height=half_w * (2.45 / 3.55)), "", RLImage(slot_buf, width=half_w, height=half_w * (2.45 / 3.55))]],
        colWidths=[half_w, 6 * mm, half_w],
    )
    charts_tbl.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(charts_tbl)
    story.append(Spacer(1, 10))

    story.append(Paragraph("Medication Adherence Breakdown", s_h2))
    med_table_data = [["Medicine", "Dosage", "Time", "Taken", "Missed", "Pending", "Adherence"]]
    if data["med_rows"]:
        for m in data["med_rows"]:
            pct = m["adherence_pct"]
            pct_str = f"{pct:.1f}%" if pct is not None else "—"
            pcol = _adherence_color(pct)
            med_table_data.append(
                [
                    Paragraph(f"<b>{m['name']}</b>", s_small),
                    m["dosage"] or "—",
                    m["time_label"],
                    str(m["taken"]),
                    str(m["missed"]),
                    str(m["pending"]),
                    Paragraph(f"<font color='{pcol}'><b>{pct_str}</b></font>", s_small),
                ]
            )
    else:
        med_table_data.append(["No approved medications scheduled yet.", "", "", "0", "0", "0", "—"])

    mt = Table(
        med_table_data,
        colWidths=[content_w * 0.28, content_w * 0.14, content_w * 0.15, content_w * 0.10, content_w * 0.10, content_w * 0.10, content_w * 0.13],
        repeatRows=1,
    )
    mt.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), c_navy),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.6),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, c_surface]),
                ("GRID", (0, 0), (-1, -1), 0.4, c_border),
                ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(mt)
    story.append(Spacer(1, 12))

    # Tasks & Appointments Summary
    if data["tasks"] or data["appointments"]:
        story.append(Paragraph("Tasks &amp; Appointments Summary", s_h2))
        ta_rows = [["Type", "Title / Doctor", "Scheduled", "Status"]]
        for t in data["tasks"][:8]:
            ta_rows.append(["Routine Task", Paragraph(t["title"], s_small), str(t["due_at"] or "—").replace("T", " "), str(t["status"]).title()])
        for a in data["appointments"][:6]:
            ta_rows.append(["Appointment", Paragraph(f"{a['doctor_name']} ({a['specialty']})", s_small), str(a["appointment_at"] or "—").replace("T", " "), str(a["status"]).title()])
        tat = Table(ta_rows, colWidths=[content_w * 0.18, content_w * 0.42, content_w * 0.24, content_w * 0.16], repeatRows=1)
        tat.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), c_surface),
                    ("TEXTCOLOR", (0, 0), (-1, 0), c_navy),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 7.4),
                    ("GRID", (0, 0), (-1, -1), 0.4, c_border),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, c_surface]),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(tat)

    # ---- PAGE 3: Exceptions Log & Physician Sign-Off ----
    story.append(PageBreak())
    story.append(Paragraph("Chronological Missed-Dose &amp; SOS Events Log", s_h2))
    exc_rows = [["Date (IST)", "Time", "Event Type", "Details", "Status"]]
    if data["exceptions"]:
        for ev in data["exceptions"]:
            tcol = HEX_CORAL if ev["type"] == "SOS Alert" else HEX_AMBER
            exc_rows.append(
                [
                    ev["date"],
                    ev["time"],
                    Paragraph(f"<font color='{tcol}'><b>{ev['type']}</b></font>", s_small),
                    Paragraph(ev["details"], s_small),
                    ev["status"],
                ]
            )
    else:
        exc_rows.append(["—", "—", "—", "No missed-dose or SOS events recorded in this period.", "Clear"])

    et = Table(exc_rows, colWidths=[content_w * 0.16, content_w * 0.12, content_w * 0.16, content_w * 0.42, content_w * 0.14], repeatRows=1)
    et.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), c_navy),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.4),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, c_surface]),
                ("GRID", (0, 0), (-1, -1), 0.4, c_border),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(et)
    story.append(Spacer(1, 18))

    # Writable Physician Observations Box
    story.append(Paragraph("Physician Observations &amp; Dosage Adjustments", s_h2))
    obs_lines = [[""] for _ in range(7)]
    obs_tbl = Table(obs_lines, colWidths=[content_w], rowHeights=[9 * mm] * 7)
    obs_tbl.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.85, c_navy),
                ("LINEBELOW", (0, 0), (-1, -2), 0.45, c_border),
                ("BACKGROUND", (0, 0), (-1, -1), colors.white),
            ]
        )
    )
    story.append(obs_tbl)
    story.append(Spacer(1, 16))

    sig_tbl = Table(
        [
            [
                Paragraph(f"<font color='{HEX_MUTED}' size='7'>Doctor Name &amp; Reg. No.</font>", s_lbl),
                "",
                Paragraph(f"<font color='{HEX_MUTED}' size='7'>Signature &amp; Date</font>", s_lbl),
            ]
        ],
        colWidths=[content_w * 0.46, content_w * 0.08, content_w * 0.46],
    )
    sig_tbl.setStyle(
        TableStyle(
            [
                ("LINEABOVE", (0, 0), (0, 0), 0.75, c_navy),
                ("LINEABOVE", (2, 0), (2, 0), 0.75, c_navy),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(sig_tbl)

    pdf_buf = io.BytesIO()
    doc = SimpleDocTemplate(
        pdf_buf,
        pagesize=A4,
        leftMargin=margin_x,
        rightMargin=margin_x,
        topMargin=18 * mm,
        bottomMargin=19 * mm,
        title=f"APNATVA Clinical Report - {el.get('login_code') or elderly_id}",
        author="APNATVA Care Intelligence",
    )
    doc.build(story, canvasmaker=NumberedCanvas)
    pdf_buf.seek(0)
    return pdf_buf.getvalue()


@health_report_bp.get("/api/caregiver/report/pdf")
@login_required
@role_required("caregiver")
def api_caregiver_report_pdf():
    conn = get_db()
    requested_elder = request.args.get("elder_id") or request.args.get("elderly_id")
    eid, err_status, err_msg = get_authorized_elder_id(conn, requested_elder)
    if err_status:
        return jsonify({"ok": False, "error": err_msg}), err_status
    if eid is None:
        return jsonify({"ok": False, "error": "Please select or register an elder first."}), 404
    if not caregiver_owns_elder(conn, int(session["user_id"]), eid):
        return jsonify({"ok": False, "error": "Forbidden: you are not authorized for this elder."}), 403

    raw_days = request.args.get("days", "30")
    try:
        days = int(raw_days)
    except (TypeError, ValueError):
        days = 30
    days = max(1, min(90, days))

    try:
        data = _collect_report_data(conn, eid, days)
        pdf_bytes = _render_pdf_bytes(data)
    except ImportError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": f"PDF dependency missing ({exc.name}). Install with: pip install reportlab matplotlib pillow",
                }
            ),
            503,
        )
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Failed to generate clinical PDF: {exc}"}), 500

    elder_code = str(data["elder"].get("login_code") or f"ELD{eid}").replace(" ", "_")
    filename = f"APNATVA_Clinical_Report_{elder_code}_{days}d.pdf"
    return Response(
        pdf_bytes,
        status=200,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
