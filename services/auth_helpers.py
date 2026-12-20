"""Authentication, role authorization, and multi-elder isolation helpers."""

from __future__ import annotations

import re
import secrets
import sqlite3
from functools import wraps
from typing import Any, Callable

from flask import jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

MAX_ELDERS_PER_CAREGIVER = 3
ELDER_PIN_LENGTH = 4
ELDER_PIN_RE = re.compile(r"^\d{4}$")


def short_name(full_name: str) -> str:
    return full_name.split("(")[0].strip() or full_name.strip()


def derive_friendly_name(full_name: str, language_pref: str = "hinglish") -> str:
    """Derive a warm, respectful salutation from a real profile name."""
    cleaned = (full_name or "").split("(")[0].strip()
    if not cleaned:
        return "जी" if language_pref == "hindi" else "Ji"
    first = cleaned.split()[0].strip() or cleaned
    if first.lower().endswith(("ji", "jee")):
        return first
    return f"{first} जी" if language_pref == "hindi" else f"{first} Ji"


def is_api_request() -> bool:
    return request.path.startswith("/api/")


def generate_unique_login_code(conn: sqlite3.Connection) -> str:
    for _ in range(120):
        code = f"APN-{1000 + secrets.randbelow(9000)}"
        exists = conn.execute(
            "SELECT 1 FROM users WHERE LOWER(login_code) = LOWER(?)", (code,)
        ).fetchone()
        if not exists:
            return code
    raise RuntimeError("Could not allocate a unique APN login code.")


def generate_simple_pin() -> str:
    return f"{1000 + secrets.randbelow(9000)}"


def is_valid_elder_pin(pin: str | None) -> bool:
    return bool(ELDER_PIN_RE.match(str(pin or "").strip()))


def is_pin_unique_among_elders(
    conn: sqlite3.Connection,
    pin: str,
    *,
    exclude_user_id: int | None = None,
) -> bool:
    """Return True if no other active elderly user currently hashes to this numeric PIN."""
    rows = conn.execute(
        "SELECT id, password_hash FROM users WHERE role = 'elderly' AND is_active = 1"
    ).fetchall()
    for row in rows:
        if exclude_user_id is not None and int(row["id"]) == int(exclude_user_id):
            continue
        if check_password_hash(str(row["password_hash"]), pin):
            return False
    return True


def generate_unique_numeric_pin(
    conn: sqlite3.Connection,
    *,
    exclude_user_id: int | None = None,
) -> str:
    """Generate a fresh unique 4-digit numeric PIN for an elderly account."""
    for _ in range(120):
        candidate = generate_simple_pin()
        if is_pin_unique_among_elders(conn, candidate, exclude_user_id=exclude_user_id):
            return candidate
    raise RuntimeError("Could not allocate a unique 4-digit numeric PIN.")


def set_user_session(user_row: sqlite3.Row, elderly_id: int | None = None) -> None:
    session.clear()
    session.permanent = True
    session["user_id"] = int(user_row["id"])
    session["role"] = str(user_row["role"])
    session["name"] = str(user_row["full_name"])
    session["email"] = str(user_row["email"])
    session["language_pref"] = str(user_row["language_pref"])
    if "login_code" in user_row.keys() and user_row["login_code"]:
        session["login_code"] = str(user_row["login_code"])
    if elderly_id is not None:
        session["elderly_id"] = int(elderly_id)


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if "user_id" not in session:
            if is_api_request():
                return jsonify({"ok": False, "error": "Authentication required."}), 401
            if request.path.startswith("/caregiver"):
                return redirect(url_for("auth.caregiver_login"))
            return redirect(url_for("auth.elderly_login"))
        return view(*args, **kwargs)

    return wrapped


def role_required(*allowed_roles: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if "user_id" not in session:
                if is_api_request():
                    return jsonify({"ok": False, "error": "Authentication required."}), 401
                target = (
                    "auth.caregiver_login"
                    if "caregiver" in allowed_roles and "elderly" not in allowed_roles
                    else "auth.elderly_login"
                )
                return redirect(url_for(target))

            current_role = session.get("role")
            if current_role not in allowed_roles:
                if is_api_request():
                    return (
                        jsonify(
                            {
                                "ok": False,
                                "error": "You do not have permission to access this resource.",
                            }
                        ),
                        403,
                    )
                return (
                    render_template(
                        "index.html",
                        access_error=f"This page is for {'/'.join(allowed_roles)} accounts. You are signed in as {current_role}.",
                    ),
                    403,
                )
            return view(*args, **kwargs)

        return wrapped

    return decorator


def caregiver_owns_elder(
    conn: sqlite3.Connection, caregiver_user_id: int, elderly_id: int
) -> bool:
    """Return True ONLY if primary caregiver OR explicitly approved co-caregiver."""
    row = conn.execute(
        """
        SELECT 1
        FROM elderly_profiles ep
        WHERE ep.id = ?
          AND (
            ep.primary_caregiver_id = ?
            OR EXISTS (
              SELECT 1
              FROM caregivers c
              JOIN elder_caregivers ec ON ec.caregiver_id = c.id AND ec.elderly_id = ep.id
              WHERE c.elderly_id = ep.id
                AND c.user_id = ?
                AND ec.status = 'approved'
            )
          )
        LIMIT 1
        """,
        (elderly_id, caregiver_user_id, caregiver_user_id),
    ).fetchone()
    return row is not None


def is_primary_caregiver_for_elder(
    conn: sqlite3.Connection, caregiver_user_id: int, elderly_id: int
) -> bool:
    """Return True strictly if user is the Primary Caregiver for this elder."""
    row = conn.execute(
        """
        SELECT 1
        FROM elderly_profiles ep
        WHERE ep.id = ?
          AND (
            ep.primary_caregiver_id = ?
            OR EXISTS (
              SELECT 1 FROM caregivers c
              JOIN elder_caregivers ec ON ec.caregiver_id = c.id AND ec.elderly_id = ep.id
              WHERE c.elderly_id = ep.id AND c.user_id = ? AND ec.role = 'primary' AND ec.status = 'approved'
            )
          )
        LIMIT 1
        """,
        (elderly_id, caregiver_user_id, caregiver_user_id),
    ).fetchone()
    return row is not None


def get_approved_caregiver_user_ids(conn: sqlite3.Connection, elderly_id: int) -> list[int]:
    """Return user IDs of the primary caregiver and ALL approved co-caregivers for an elder."""
    rows = conn.execute(
        """
        SELECT DISTINCT uid FROM (
            SELECT ep.primary_caregiver_id AS uid
            FROM elderly_profiles ep
            WHERE ep.id = ? AND ep.primary_caregiver_id IS NOT NULL
            UNION
            SELECT c.user_id AS uid
            FROM caregivers c
            JOIN elder_caregivers ec ON ec.caregiver_id = c.id AND ec.elderly_id = c.elderly_id
            WHERE c.elderly_id = ? AND ec.status = 'approved'
        )
        """,
        (elderly_id, elderly_id),
    ).fetchall()
    return [int(r["uid"]) for r in rows if r["uid"] is not None]


def get_elder_by_id(conn: sqlite3.Connection, elderly_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT
            ep.id AS elderly_id,
            ep.user_id,
            ep.primary_caregiver_id,
            ep.display_name,
            ep.age,
            ep.blood_group,
            ep.location,
            ep.medical_conditions,
            ep.emergency_contact_phone,
            COALESCE(ep.nudge_delay_mins, 5) AS nudge_delay_mins,
            COALESCE(ep.escalate_delay_mins, 10) AS escalate_delay_mins,
            u.full_name,
            u.email,
            u.login_code,
            u.language_pref
        FROM elderly_profiles ep
        JOIN users u ON u.id = ep.user_id
        WHERE ep.id = ?
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["elderly_id"]),
        "user_id": int(row["user_id"]),
        "primary_caregiver_id": int(row["primary_caregiver_id"]) if row["primary_caregiver_id"] else None,
        "full_name": row["full_name"],
        "display_name": row["display_name"],
        "friendly_name": derive_friendly_name(row["full_name"], row["language_pref"]),
        "age": row["age"],
        "blood_group": row["blood_group"],
        "location": row["location"],
        "medical_conditions": row["medical_conditions"],
        "emergency_contact_phone": row["emergency_contact_phone"],
        "nudge_delay_mins": int(row["nudge_delay_mins"]),
        "escalate_delay_mins": int(row["escalate_delay_mins"]),
        "email": row["email"],
        "login_code": row["login_code"] or "",
        "language_pref": row["language_pref"],
    }


def get_caregiver_elders(
    conn: sqlite3.Connection, caregiver_user_id: int
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT DISTINCT
            ep.id AS elderly_id,
            ep.user_id,
            ep.display_name,
            ep.age,
            ep.blood_group,
            ep.location,
            ep.medical_conditions,
            ep.emergency_contact_phone,
            COALESCE(ep.nudge_delay_mins, 5) AS nudge_delay_mins,
            COALESCE(ep.escalate_delay_mins, 10) AS escalate_delay_mins,
            u.full_name,
            u.email,
            u.login_code,
            u.language_pref
        FROM elderly_profiles ep
        JOIN users u ON u.id = ep.user_id
        WHERE ep.primary_caregiver_id = ?
           OR EXISTS (
             SELECT 1
             FROM caregivers c
             JOIN elder_caregivers ec ON ec.caregiver_id = c.id AND ec.elderly_id = ep.id
             WHERE c.elderly_id = ep.id
               AND c.user_id = ?
               AND ec.status = 'approved'
           )
        ORDER BY ep.id ASC
        """,
        (caregiver_user_id, caregiver_user_id),
    ).fetchall()

    elders: list[dict[str, Any]] = []
    for row in rows:
        eid = int(row["elderly_id"])
        stats = conn.execute(
            """
            SELECT
                COUNT(*) AS total_approved,
                SUM(CASE WHEN last_taken_status = 'unconfirmed' THEN 1 ELSE 0 END) AS pending_meds_count,
                SUM(CASE WHEN last_taken_status = 'confirmed' THEN 1 ELSE 0 END) AS taken_count,
                SUM(CASE WHEN last_taken_status = 'skipped' THEN 1 ELSE 0 END) AS skipped_count
            FROM medication_schedules
            WHERE elderly_id = ? AND is_active = 1 AND approval_status = 'approved'
            """,
            (eid,),
        ).fetchone()
        unread = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notifications WHERE elderly_id = ? AND COALESCE(recipient_role, 'caregiver') = 'caregiver' AND is_read = 0",
            (eid,),
        ).fetchone()
        elders.append(
            {
                "id": eid,
                "user_id": int(row["user_id"]),
                "name": row["display_name"],
                "full_name": row["full_name"],
                "display_name": row["display_name"],
                "friendly_name": derive_friendly_name(row["full_name"], row["language_pref"]),
                "age": row["age"],
                "blood_group": row["blood_group"],
                "location": row["location"],
                "medical_conditions": row["medical_conditions"],
                "emergency_contact_phone": row["emergency_contact_phone"],
                "nudge_delay_mins": int(row["nudge_delay_mins"]) if "nudge_delay_mins" in row.keys() else 5,
                "escalate_delay_mins": int(row["escalate_delay_mins"]) if "escalate_delay_mins" in row.keys() else 10,
                "email": row["email"],
                "login_code": row["login_code"] or "",
                "language_pref": row["language_pref"],
                "total_approved": int(stats["total_approved"] or 0),
                "pending_meds_count": int(stats["pending_meds_count"] or 0),
                "taken_count": int(stats["taken_count"] or 0),
                "skipped_count": int(stats["skipped_count"] or 0),
                "unread_notifications": int(unread["cnt"] or 0),
            }
        )
    return elders


def get_authorized_elder_id(
    conn: sqlite3.Connection,
    requested_elder_id: int | str | None = None,
) -> tuple[int | None, int | None, str | None]:
    """Resolve and strictly authorize the target elderly_id.

    Returns (elderly_id, error_status, error_message).
    """
    role = session.get("role")
    user_id = session.get("user_id")
    if not user_id:
        return None, 401, "Authentication required."

    if role == "elderly":
        row = conn.execute(
            "SELECT id FROM elderly_profiles WHERE user_id = ? LIMIT 1",
            (int(user_id),),
        ).fetchone()
        if row is None:
            return None, 404, "No elderly profile found for your account."
        own_id = int(row["id"])
        if requested_elder_id is not None and str(requested_elder_id).strip() != "":
            try:
                if int(requested_elder_id) != own_id:
                    return None, 403, "Forbidden: you can only access your own profile."
            except ValueError:
                return None, 400, "Invalid elderly_id."
        return own_id, None, None

    if requested_elder_id is not None and str(requested_elder_id).strip() != "":
        try:
            req_id = int(requested_elder_id)
        except ValueError:
            return None, 400, "Invalid elderly_id."
        if not caregiver_owns_elder(conn, int(user_id), req_id):
            return None, 403, "Forbidden: this elderly profile does not belong to your caregiver account."
        session["active_elderly_id"] = req_id
        return req_id, None, None

    active_id = session.get("active_elderly_id")
    if active_id is not None:
        try:
            aid = int(active_id)
            if caregiver_owns_elder(conn, int(user_id), aid):
                return aid, None, None
        except (TypeError, ValueError):
            pass

    elders = get_caregiver_elders(conn, int(user_id))
    if not elders:
        session.pop("active_elderly_id", None)
        return None, None, None

    first_id = elders[0]["id"]
    session["active_elderly_id"] = first_id
    return first_id, None, None


def get_elderly_for_current_user(conn: sqlite3.Connection) -> dict[str, Any] | None:
    eid, err_status, _ = get_authorized_elder_id(conn)
    if err_status or eid is None:
        return None
    return get_elder_by_id(conn, eid)


def get_primary_caregiver(
    conn: sqlite3.Connection, elderly_id: int
) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT c.id AS caregiver_id, u.id AS user_id, u.full_name, u.email,
               c.relationship, c.is_primary
        FROM caregivers c
        JOIN users u ON u.id = c.user_id
        WHERE c.elderly_id = ?
        ORDER BY c.is_primary DESC, c.id ASC
        LIMIT 1
        """,
        (elderly_id,),
    ).fetchone()
    if row is None:
        ep = conn.execute(
            "SELECT primary_caregiver_id FROM elderly_profiles WHERE id = ?",
            (elderly_id,),
        ).fetchone()
        if ep and ep["primary_caregiver_id"]:
            u = conn.execute(
                "SELECT id, full_name, email FROM users WHERE id = ?",
                (int(ep["primary_caregiver_id"]),),
            ).fetchone()
            if u:
                return {
                    "id": None,
                    "user_id": int(u["id"]),
                    "full_name": u["full_name"],
                    "short_name": short_name(u["full_name"]),
                    "email": u["email"],
                    "relationship": "Primary Caregiver",
                    "is_primary": True,
                }
        return None
    return {
        "id": int(row["caregiver_id"]),
        "user_id": int(row["user_id"]),
        "full_name": row["full_name"],
        "short_name": short_name(row["full_name"]),
        "email": row["email"],
        "relationship": row["relationship"],
        "is_primary": bool(row["is_primary"]),
    }


def get_caregiver_row_for_user(
    conn: sqlite3.Connection, user_id: int, elderly_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT c.*, u.full_name
        FROM caregivers c
        JOIN users u ON u.id = c.user_id
        WHERE c.user_id = ? AND c.elderly_id = ?
        LIMIT 1
        """,
        (user_id, elderly_id),
    ).fetchone()
