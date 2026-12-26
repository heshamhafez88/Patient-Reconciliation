import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, Request, status

from .database import get_db

PBKDF2_ITERATIONS = 260_000
SESSION_TTL_HOURS = 12
SESSION_COOKIE_NAME = "ut_session"


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hash_password(password: str, salt: Optional[str] = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iter_str, salt, expected_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    )
    return hmac.compare_digest(dk.hex(), expected_hex)


def create_session(conn: sqlite3.Connection, user_id: int, user_agent: str = "") -> str:
    token = secrets.token_urlsafe(32)
    created_at = datetime.now()
    expires_at = created_at + timedelta(hours=SESSION_TTL_HOURS)
    conn.execute(
        """
        INSERT INTO sessions (token, user_id, created_at, expires_at, user_agent)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            token,
            user_id,
            created_at.strftime("%Y-%m-%d %H:%M:%S"),
            expires_at.strftime("%Y-%m-%d %H:%M:%S"),
            (user_agent or "")[:200],
        ),
    )
    conn.execute(
        "UPDATE users SET last_login = ? WHERE id = ?",
        (created_at.strftime("%Y-%m-%d %H:%M:%S"), user_id),
    )
    conn.commit()
    return token


def revoke_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
    conn.commit()


def revoke_all_sessions(conn: sqlite3.Connection, except_token: Optional[str] = None) -> int:
    if except_token:
        cur = conn.execute("DELETE FROM sessions WHERE token != ?", (except_token,))
    else:
        cur = conn.execute("DELETE FROM sessions")
    conn.commit()
    return cur.rowcount


def extract_token(request: Request) -> Optional[str]:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token
    return None


def effective_permissions(user_row: dict) -> dict:
    role = user_row["role"]
    if role == "admin":
        return {
            "can_import": True,
            "can_edit_followup": True,
            "can_edit_category": True,
            "can_manage_categories": True,
            "can_view_reports": True,
            "can_add_manual_case": True,
            "can_view_dashboard_kpis": True,
            "can_edit_amounts": True,
            "can_print": True,
            "can_export": True,
            "can_delete": True,
            "can_backup": True,
            "can_manage_users": True,
        }
    if role == "readonly":
        return {
            "can_import": False,
            "can_edit_followup": False,
            "can_edit_category": False,
            "can_manage_categories": False,
            "can_view_reports": False,
            "can_add_manual_case": False,
            "can_view_dashboard_kpis": False,
            "can_edit_amounts": False,
            "can_print": False,
            "can_export": False,
            "can_delete": False,
            "can_backup": False,
            "can_manage_users": False,
        }
    # collector
    return {
        "can_import": bool(user_row.get("can_import", 0)),
        "can_edit_followup": bool(user_row.get("can_edit_followup", 1)),
        "can_edit_category": bool(user_row.get("can_edit_category", 0)),
        "can_manage_categories": bool(user_row.get("can_manage_categories", 0)),
        "can_view_reports": bool(user_row.get("can_view_reports", 0)),
        "can_add_manual_case": bool(user_row.get("can_add_manual_case", 0)),
        "can_view_dashboard_kpis": bool(user_row.get("can_view_dashboard_kpis", 0)),
        "can_edit_amounts": bool(user_row.get("can_edit_amounts", 0)),
        "can_print": bool(user_row.get("can_print", 0)),
        "can_export": bool(user_row.get("can_export", 0)),
        "can_delete": False,
        "can_backup": False,
        "can_manage_users": False,
    }


def serialize_user(row: sqlite3.Row) -> dict:
    d = dict(row)
    d.pop("password_hash", None)
    d["is_active"] = bool(d.get("is_active", 1))
    d["must_change_password"] = bool(d.get("must_change_password", 0))
    d["can_import"] = bool(d.get("can_import", 0))
    d["can_edit_followup"] = bool(d.get("can_edit_followup", 0))
    d["can_edit_category"] = bool(d.get("can_edit_category", 0))
    d["can_manage_categories"] = bool(d.get("can_manage_categories", 0))
    d["can_view_reports"] = bool(d.get("can_view_reports", 0))
    d["can_add_manual_case"] = bool(d.get("can_add_manual_case", 0))
    d["can_view_dashboard_kpis"] = bool(d.get("can_view_dashboard_kpis", 0))
    d["can_edit_amounts"] = bool(d.get("can_edit_amounts", 0))
    d["can_print"] = bool(d.get("can_print", 0))
    d["can_export"] = bool(d.get("can_export", 0))
    d["permissions"] = effective_permissions(d)
    return d


def get_current_user(request: Request) -> dict:
    token = extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="يرجى تسجيل الدخول للمتابعة",
        )
    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT u.*, s.expires_at, s.token AS session_token
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="انتهت الجلسة، يرجى تسجيل الدخول مجدداً",
            )
        if row["expires_at"] < now_str():
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="انتهت صلاحية الجلسة، يرجى تسجيل الدخول مجدداً",
            )
        if not row["is_active"]:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="تم إيقاف هذا الحساب من قبل مدير النظام",
            )
        user = serialize_user(row)
        user["session_token"] = token
        return user
    finally:
        conn.close()


def require_permission(perm_key: str, error_msg: str = "ليس لديك صلاحية لتنفيذ هذه العملية"):
    def _dep(user: dict = Depends(get_current_user)) -> dict:
        if not user["permissions"].get(perm_key, False):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=error_msg)
        return user

    return _dep


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="هذه العملية متاحة لمدير النظام فقط",
        )
    return user
