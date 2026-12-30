import math
import shutil
import socket
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import (
    APP_NAME,
    ARABIC_MONTHS,
    BACKUPS_DIR,
    CATEGORY_OPTIONS,
    DB_PATH,
    DISCOUNT_SCANS_DIR,
    FOLLOWUP_STATUSES,
    ROLE_LABELS,
    SERVER_PORT,
    STATIC_DIR,
)
from .database import create_backup, get_db, init_db, log_audit, reset_patient_data, restore_backup_file
from .exporter import build_cases_excel
from .importer import import_file_to_db, reprocess_existing_dates, resolve_date_pair
from .reconciler import apply_reconciliation, preview_reconciliation
from .scanner import scan_from_wia
from .security import (
    SESSION_COOKIE_NAME,
    create_session,
    get_current_user,
    hash_password,
    now_str,
    require_admin,
    require_permission,
    revoke_all_sessions,
    revoke_session,
    serialize_user,
    verify_password,
)

app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None)


@app.on_event("startup")
def on_startup():
    init_db()


# Mount static assets
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ─── Pydantic Models ───────────────────────────────────────────────

class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=4, max_length=128)


class CaseFollowupUpdate(BaseModel):
    followup_status: str
    collected_amount: float = Field(default=0.0, ge=0)
    remaining_amount: Optional[float] = None
    discount: Optional[float] = None
    # Incremental follow-up mode (relative to prev_remaining)
    new_paid: Optional[float] = Field(default=None, ge=0)
    new_remaining: Optional[float] = None
    last_contact_date: Optional[str] = ""
    next_followup_date: Optional[str] = ""
    assigned_to: Optional[str] = ""
    notes: Optional[str] = ""
    phone: Optional[str] = None
    category: Optional[str] = None
    # Editable core fields (complete missing data directly in Drawer)
    mrn: Optional[str] = None
    eps: Optional[str] = None
    patient_name: Optional[str] = None
    adm_date: Optional[str] = None
    disch_date: Optional[str] = None
    bal_to_be_paid: Optional[float] = Field(default=None, ge=0)


class CaseCreateRequest(BaseModel):
    mrn: Optional[str] = ""
    eps: Optional[str] = ""
    patient_name: str = ""
    adm_date: Optional[str] = ""
    disch_date: Optional[str] = ""
    bal_to_be_paid: float = Field(default=0.0, ge=0)
    category: str = "تعهدات"
    followup_status: str = "قيد المتابعة"
    collected_amount: float = Field(default=0.0, ge=0)
    last_contact_date: Optional[str] = ""
    next_followup_date: Optional[str] = ""
    assigned_to: Optional[str] = ""
    notes: Optional[str] = ""
    phone: Optional[str] = ""


class CaseQuickUpdate(BaseModel):
    notes: Optional[str] = None
    phone: Optional[str] = None
    category: Optional[str] = None


class CategoryCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    bg_color: str = "#f8fafc"
    border_color: str = "#0f4c81"


class CategoryUpdateRequest(BaseModel):
    name: Optional[str] = None
    bg_color: Optional[str] = None
    border_color: Optional[str] = None


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=50)
    display_name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=4, max_length=128)
    role: str
    is_active: bool = True
    can_import: bool = False
    can_edit_followup: bool = False
    can_edit_category: bool = False
    can_manage_categories: bool = False
    can_view_reports: bool = False
    can_add_manual_case: bool = False
    can_view_dashboard_kpis: bool = False
    can_edit_amounts: bool = False
    can_print: bool = False
    can_export: bool = False


class UserUpdateRequest(BaseModel):
    display_name: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None
    can_import: Optional[bool] = None
    can_edit_followup: Optional[bool] = None
    can_edit_category: Optional[bool] = None
    can_manage_categories: Optional[bool] = None
    can_view_reports: Optional[bool] = None
    can_add_manual_case: Optional[bool] = None
    can_view_dashboard_kpis: Optional[bool] = None
    can_edit_amounts: Optional[bool] = None
    can_print: Optional[bool] = None
    can_export: Optional[bool] = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=4, max_length=128)


class ResetDataRequest(BaseModel):
    confirm_text: str


class ReconcileApplyRequest(BaseModel):
    filename: str
    items: List[dict]


# ─── Root & Health ─────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h1>Missing static/index.html</h1>", status_code=500)
    return FileResponse(str(index_file))


@app.get("/api/health")
def health():
    return {"status": "ok", "app": APP_NAME}


@app.get("/api/meta")
def meta():
    return {
        "app_name": APP_NAME,
        "statuses": FOLLOWUP_STATUSES,
        "months": ARABIC_MONTHS,
        "roles": ROLE_LABELS,
        "categories": CATEGORY_OPTIONS,
    }


# ─── Authentication ────────────────────────────────────────────────

@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request, response: Response):
    username = payload.username.strip()
    if not username or not payload.password:
        raise HTTPException(status_code=400, detail="يرجى إدخال اسم المستخدم وكلمة المرور")

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        if not row or not verify_password(payload.password, row["password_hash"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="اسم المستخدم أو كلمة المرور غير صحيحة",
            )
        if not row["is_active"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="هذا الحساب موقوف حالياً، يرجى مراجعة مدير النظام",
            )

        token = create_session(
            conn,
            row["id"],
            user_agent=request.headers.get("user-agent", ""),
        )
        log_audit(
            conn,
            action="تسجيل دخول",
            category="auth",
            username=row["username"],
            display_name=row["display_name"],
            details="تم تسجيل الدخول بنجاح",
        )
        conn.commit()

        fresh = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
        user_data = serialize_user(fresh)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=12 * 3600,
        )
        return {"token": token, "user": user_data}
    finally:
        conn.close()


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        revoke_session(conn, user["session_token"])
        log_audit(
            conn,
            action="تسجيل خروج",
            category="auth",
            username=user["username"],
            display_name=user["display_name"],
            details="تم تسجيل الخروج وإنهاء الجلسة",
        )
        conn.commit()
    finally:
        conn.close()
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}


@app.post("/api/auth/logout-all")
def logout_all(user: dict = Depends(require_admin)):
    conn = get_db()
    try:
        count = revoke_all_sessions(conn, except_token=user["session_token"])
        log_audit(
            conn,
            action="إنهاء جميع الجلسات",
            category="auth",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم تسجيل الخروج من جميع الأجهزة الأخرى ({count} جلسة)",
        )
        conn.commit()
        return {"ok": True, "revoked_count": count}
    finally:
        conn.close()


@app.get("/api/auth/me")
def me(user: dict = Depends(get_current_user)):
    u = dict(user)
    u.pop("session_token", None)
    return {"user": u}


@app.post("/api/auth/change-password")
def change_password(payload: ChangePasswordRequest, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        if not row or not verify_password(payload.current_password, row["password_hash"]):
            raise HTTPException(status_code=400, detail="كلمة المرور الحالية غير صحيحة")
        if payload.current_password == payload.new_password:
            raise HTTPException(status_code=400, detail="يجب أن تكون كلمة المرور الجديدة مختلفة عن الحالية")

        ts = now_str()
        conn.execute(
            """
            UPDATE users
            SET password_hash = ?, must_change_password = 0, updated_at = ?
            WHERE id = ?
            """,
            (hash_password(payload.new_password), ts, user["id"]),
        )
        log_audit(
            conn,
            action="تغيير كلمة المرور",
            category="auth",
            username=user["username"],
            display_name=user["display_name"],
            details="قام المستخدم بتغيير كلمة المرور الخاصة بحسابه",
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def _safe_float(v) -> float:
    try:
        f = float(v or 0.0)
        return f if math.isfinite(f) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _sanitize_row(r) -> dict:
    d = dict(r)
    for k in ("bal_to_be_paid", "collected_amount", "remaining_amount", "mrn_total_bal", "mrn_total_collected", "mrn_total_remaining"):
        if k in d:
            d[k] = round(_safe_float(d[k]), 2)
    return d

def _build_order_by(sort_by: str = "remaining", sort_dir: str = "desc") -> str:
    sb = (sort_by or "remaining").strip().lower()
    sd = "ASC" if (sort_dir or "desc").strip().lower() == "asc" else "DESC"
    total_first = "COALESCE(c.is_total_row, 0) ASC"

    if sb == "disch_date":
        return f"{total_first}, CASE WHEN c.disch_date IS NULL OR c.disch_date = '' THEN 1 ELSE 0 END ASC, c.disch_date {sd}, c.id DESC"
    if sb == "patient_name":
        return f"{total_first}, CASE WHEN TRIM(COALESCE(c.patient_name, '')) = '' THEN 1 ELSE 0 END ASC, LOWER(TRIM(c.patient_name)) {sd}, c.id DESC"
    # Default: numeric sort on remaining_amount with NULL/0 pinned at the bottom
    return (
        f"{total_first}, "
        "CASE WHEN c.remaining_amount IS NULL OR CAST(c.remaining_amount AS REAL) = 0 THEN 1 ELSE 0 END ASC, "
        f"CAST(c.remaining_amount AS REAL) {sd}, "
        "c.id DESC"
    )


def _build_cases_query(
    *,
    year: Optional[int] = None,
    month: Optional[int] = None,
    category: Optional[str] = None,
    followup_status: Optional[str] = None,
    search: Optional[str] = None,
    duplicates_only: bool = False,
    missing_only: bool = False,
    include_deleted: bool = False,
    sort_by: str = "remaining",
    sort_dir: str = "desc",
):
    where = []
    params: list = []

    if not include_deleted:
        where.append("c.is_deleted = 0")
    if year is not None:
        where.append("c.disch_year = ?")
        params.append(year)
    if month is not None:
        where.append("c.disch_month = ?")
        params.append(month)
    if category:
        where.append("c.category = ?")
        params.append(category)
    if followup_status:
        where.append("c.followup_status = ?")
        params.append(followup_status)
    if search:
        like = f"%{search.strip()}%"
        where.append("(COALESCE(c.mrn, '') LIKE ? OR c.patient_name LIKE ? OR COALESCE(c.eps, '') LIKE ? OR c.assigned_to LIKE ? OR c.notes LIKE ? OR COALESCE(c.phone, '') LIKE ? OR c.raw_adm_date LIKE ? OR c.raw_disch_date LIKE ?)")
        params.extend([like, like, like, like, like, like, like, like])
    if duplicates_only:
        where.append("COALESCE(d.mrn_count, 1) > 1")
    if missing_only:
        where.append("COALESCE(c.has_missing_data, 0) = 1")

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    order_sql = _build_order_by(sort_by, sort_dir)

    sql = f"""
        SELECT
            c.*,
            COALESCE(d.mrn_count, 1) AS mrn_count,
            COALESCE(d.mrn_total_bal, c.bal_to_be_paid) AS mrn_total_bal,
            COALESCE(d.mrn_total_collected, c.collected_amount) AS mrn_total_collected,
            COALESCE(d.mrn_total_remaining, c.remaining_amount) AS mrn_total_remaining,
            (SELECT COUNT(*) FROM case_attachments WHERE case_id = c.id) AS attachments_count
        FROM cases c
        LEFT JOIN (
            SELECT
                mrn,
                COUNT(*) AS mrn_count,
                ROUND(SUM(bal_to_be_paid), 2) AS mrn_total_bal,
                ROUND(SUM(collected_amount), 2) AS mrn_total_collected,
                ROUND(SUM(remaining_amount), 2) AS mrn_total_remaining
            FROM cases
            WHERE is_deleted = 0 AND COALESCE(is_total_row, 0) = 0 AND mrn IS NOT NULL AND mrn != ''
            GROUP BY mrn
        ) d ON d.mrn = c.mrn AND c.mrn IS NOT NULL AND c.mrn != '' AND COALESCE(c.is_total_row, 0) = 0
        {where_sql}
        ORDER BY {order_sql}
    """
    return sql, params


# ─── Cases & Dashboard ─────────────────────────────────────────────

def _load_categories_meta(conn) -> list:
    cat_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT c.id, c.name, c.bg_color, c.border_color, c.is_default,
                   COALESCE(cnt.n, 0) AS count
            FROM categories c
            LEFT JOIN (
                SELECT COALESCE(NULLIF(TRIM(category), ''), 'تعهدات') AS cat_name, COUNT(*) AS n
                FROM cases
                WHERE is_deleted = 0 AND COALESCE(is_total_row, 0) = 0
                GROUP BY cat_name
            ) cnt ON cnt.cat_name = c.name
            ORDER BY c.is_default DESC, c.id ASC
            """
        ).fetchall()
    ]
    return cat_rows


@app.get("/api/categories")
def list_categories(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        return {"categories": _load_categories_meta(conn)}
    finally:
        conn.close()


@app.post("/api/categories")
def create_category(
    payload: CategoryCreateRequest,
    user: dict = Depends(require_permission("can_manage_categories", "ليس لديك صلاحية لإضافة أو إدارة التصنيفات")),
):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="اسم التصنيف مطلوب")
    bg_color = (payload.bg_color or "#f8fafc").strip()
    border_color = (payload.border_color or "").strip()

    conn = get_db()
    try:
        exists = conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()
        if exists:
            raise HTTPException(status_code=400, detail=f'التصنيف "{name}" موجود بالفعل')
        ts = now_str()
        cur = conn.execute(
            "INSERT INTO categories (name, bg_color, border_color, is_default, created_at) VALUES (?, ?, ?, 0, ?)",
            (name, bg_color, border_color, ts),
        )
        log_audit(
            conn,
            action="إضافة تصنيف",
            category="system",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم إضافة تصنيف جديد: {name} (خلفية: {bg_color} | شريط: {border_color or 'بدون'})",
        )
        conn.commit()
        return {"ok": True, "categories": _load_categories_meta(conn), "created_id": cur.lastrowid}
    finally:
        conn.close()


@app.put("/api/categories/{cat_id}")
def update_category(
    cat_id: int,
    payload: CategoryUpdateRequest,
    user: dict = Depends(require_permission("can_manage_categories", "ليس لديك صلاحية لتعديل التصنيفات")),
):
    conn = get_db()
    try:
        target = conn.execute("SELECT * FROM categories WHERE id = ?", (cat_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="التصنيف غير موجود")

        old_name = target["name"]
        new_name = old_name if payload.name is None else payload.name.strip()
        if not new_name:
            raise HTTPException(status_code=400, detail="اسم التصنيف لا يمكن أن يكون فارغاً")
        if new_name != old_name:
            dup = conn.execute("SELECT id FROM categories WHERE name = ? AND id != ?", (new_name, cat_id)).fetchone()
            if dup:
                raise HTTPException(status_code=400, detail=f'يوجد تصنيف آخر بنفس الاسم "{new_name}"')

        new_bg = target["bg_color"] if payload.bg_color is None else payload.bg_color.strip()
        new_border = target["border_color"] if payload.border_color is None else payload.border_color.strip()

        conn.execute(
            "UPDATE categories SET name = ?, bg_color = ?, border_color = ? WHERE id = ?",
            (new_name, new_bg, new_border, cat_id),
        )
        if new_name != old_name:
            conn.execute("UPDATE cases SET category = ? WHERE category = ?", (new_name, old_name))

        log_audit(
            conn,
            action="تعديل تصنيف",
            category="system",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تعديل تصنيف: {old_name} ← {new_name} (خلفية: {new_bg} | شريط: {new_border or 'بدون'})",
        )
        conn.commit()
        return {"ok": True, "categories": _load_categories_meta(conn)}
    finally:
        conn.close()


@app.delete("/api/categories/{cat_id}")
def delete_category(
    cat_id: int,
    user: dict = Depends(require_permission("can_manage_categories", "ليس لديك صلاحية لحذف التصنيفات")),
):
    conn = get_db()
    try:
        target = conn.execute("SELECT * FROM categories WHERE id = ?", (cat_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="التصنيف غير موجود")
        if int(target["is_default"] or 0) == 1:
            raise HTTPException(status_code=400, detail="لا يمكن حذف التصنيفات الأساسية الافتراضية")

        linked_cnt = conn.execute(
            "SELECT COUNT(*) FROM cases WHERE category = ? AND is_deleted = 0",
            (target["name"],),
        ).fetchone()[0]
        if linked_cnt > 0:
            raise HTTPException(
                status_code=400,
                detail=f'لا يمكن حذف التصنيف "{target["name"]}" لأنه مرتبط بـ {linked_cnt} حالة. يرجى نقل الحالات لتصنيف آخر أولاً.',
            )

        conn.execute("DELETE FROM categories WHERE id = ?", (cat_id,))
        log_audit(
            conn,
            action="حذف تصنيف",
            category="system",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم حذف التصنيف: {target['name']}",
        )
        conn.commit()
        return {"ok": True, "categories": _load_categories_meta(conn)}
    finally:
        conn.close()


@app.get("/api/cases")
def list_cases(
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    category: Optional[str] = Query(None),
    followup_status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    duplicates_only: bool = Query(False),
    missing_only: bool = Query(False),
    include_deleted: bool = Query(False),
    sort_by: str = Query("remaining"),
    sort_dir: str = Query("desc"),
    user: dict = Depends(get_current_user),
):
    if include_deleted and user["role"] != "admin":
        include_deleted = False

    conn = get_db()
    try:
        sql, params = _build_cases_query(
            year=year,
            month=month,
            category=category,
            followup_status=followup_status,
            search=search,
            duplicates_only=duplicates_only,
            missing_only=missing_only,
            include_deleted=include_deleted,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )
        rows = [_sanitize_row(r) for r in conn.execute(sql, params).fetchall()]

        # Load dynamic categories metadata & colors from categories table
        categories_meta = _load_categories_meta(conn)
        cat_counts = {cm["name"]: int(cm["count"]) for cm in categories_meta}
        categories = [cm["name"] for cm in categories_meta]

        missing_total_all = conn.execute(
            "SELECT COUNT(*) FROM cases WHERE is_deleted=0 AND COALESCE(has_missing_data, 0)=1"
        ).fetchone()[0]

        # Filter dropdown options (from all non-deleted cases)
        years = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT disch_year FROM cases WHERE is_deleted=0 AND disch_year IS NOT NULL ORDER BY disch_year DESC"
            ).fetchall()
        ]
        months = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT disch_month FROM cases WHERE is_deleted=0 AND disch_month IS NOT NULL ORDER BY disch_month ASC"
            ).fetchall()
        ]

        can_view_kpis = bool(user["permissions"].get("can_view_dashboard_kpis", False))
        if can_view_kpis:
            # KPIs exclude bottom summary total rows so sums are never doubled
            data_rows = [r for r in rows if not int(r.get("is_total_row") or 0)]
            total_cases = len(data_rows)
            unique_mrns = {r["mrn"] for r in data_rows if r.get("mrn")}
            dup_mrns = {r["mrn"] for r in data_rows if r.get("mrn") and int(r.get("mrn_count") or 1) > 1}
            total_due = round(sum(_safe_float(r.get("bal_to_be_paid")) for r in data_rows), 2)
            total_collected = round(sum(_safe_float(r.get("collected_amount")) for r in data_rows), 2)
            total_remaining = round(sum(_safe_float(r.get("remaining_amount")) for r in data_rows), 2)
            collection_rate = round((total_collected / total_due) * 100, 1) if total_due > 0 else 0.0
            kpis_payload = {
                "total_cases": total_cases,
                "unique_patients": len(unique_mrns),
                "duplicate_mrns": len(dup_mrns),
                "missing_data_count": int(missing_total_all),
                "total_due": total_due,
                "total_collected": total_collected,
                "total_remaining": total_remaining,
                "collection_rate": collection_rate,
            }
        else:
            kpis_payload = None

        return {
            "cases": rows,
            "kpis": kpis_payload,
            "missing_data_count": int(missing_total_all),
            "category_counts": cat_counts,
            "categories_meta": categories_meta,
            "filters": {
                "years": years,
                "months": months,
                "categories": categories,
                "statuses": FOLLOWUP_STATUSES,
            },
        }
    finally:
        conn.close()


@app.get("/api/reports/summary")
def reports_summary(
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    category: Optional[str] = Query(None),
    followup_status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    duplicates_only: bool = Query(False),
    missing_only: bool = Query(False),
    periodic_only: bool = Query(False),
    user: dict = Depends(get_current_user),
):
    can_view_reports = bool(user["permissions"].get("can_view_reports", False))
    if periodic_only and not can_view_reports:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ليس لديك صلاحية لعرض التقرير الشهري والسنوي",
        )
    conn = get_db()
    try:
        sql, params = _build_cases_query(
            year=year,
            month=month,
            category=category,
            followup_status=followup_status,
            search=search,
            duplicates_only=duplicates_only,
            missing_only=missing_only,
        )
        rows = [
            d
            for d in (_sanitize_row(r) for r in conn.execute(sql, params).fetchall())
            if not int(d.get("is_total_row") or 0)
        ]

        # Monthly & Yearly distribution
        monthly_map = {}
        yearly_map = {}
        status_map = {s: {"status": s, "count": 0, "total_due": 0.0, "total_collected": 0.0, "total_remaining": 0.0} for s in FOLLOWUP_STATUSES}
        dup_map = {}

        for r in rows:
            y = r.get("disch_year") or 0
            m = r.get("disch_month") or 0
            bal = float(r.get("bal_to_be_paid") or 0)
            col = float(r.get("collected_amount") or 0)
            rem = float(r.get("remaining_amount") or 0)

            ym_key = (y, m)
            if ym_key not in monthly_map:
                monthly_map[ym_key] = {
                    "year": y,
                    "month": m,
                    "month_name": ARABIC_MONTHS.get(m, "غير محدد"),
                    "count": 0,
                    "total_due": 0.0,
                    "total_collected": 0.0,
                    "total_remaining": 0.0,
                }
            mm = monthly_map[ym_key]
            mm["count"] += 1
            mm["total_due"] = round(mm["total_due"] + bal, 2)
            mm["total_collected"] = round(mm["total_collected"] + col, 2)
            mm["total_remaining"] = round(mm["total_remaining"] + rem, 2)

            if y not in yearly_map:
                yearly_map[y] = {
                    "year": y,
                    "count": 0,
                    "mrns": set(),
                    "total_due": 0.0,
                    "total_collected": 0.0,
                    "total_remaining": 0.0,
                }
            yy = yearly_map[y]
            yy["count"] += 1
            if r.get("mrn"):
                yy["mrns"].add(r["mrn"])
            yy["total_due"] = round(yy["total_due"] + bal, 2)
            yy["total_collected"] = round(yy["total_collected"] + col, 2)
            yy["total_remaining"] = round(yy["total_remaining"] + rem, 2)

            st = r.get("followup_status") or "قيد المتابعة"
            if st not in status_map:
                status_map[st] = {"status": st, "count": 0, "total_due": 0.0, "total_collected": 0.0, "total_remaining": 0.0}
            sm = status_map[st]
            sm["count"] += 1
            sm["total_due"] = round(sm["total_due"] + bal, 2)
            sm["total_collected"] = round(sm["total_collected"] + col, 2)
            sm["total_remaining"] = round(sm["total_remaining"] + rem, 2)

            if int(r.get("mrn_count") or 1) > 1 and r.get("mrn"):
                mrn = r["mrn"]
                if mrn not in dup_map:
                    dup_map[mrn] = {
                        "mrn": mrn,
                        "patient_name": r.get("patient_name", ""),
                        "count": int(r.get("mrn_count") or 1),
                        "eps_list": [],
                        "total_due": _safe_float(r.get("mrn_total_bal")),
                        "total_collected": _safe_float(r.get("mrn_total_collected")),
                        "total_remaining": _safe_float(r.get("mrn_total_remaining")),
                    }
                dup_map[mrn]["eps_list"].append(r.get("eps") or "")

        monthly = sorted(monthly_map.values(), key=lambda x: (x["year"], x["month"]))
        for item in monthly:
            item["collection_rate"] = round((item["total_collected"] / item["total_due"]) * 100, 1) if item["total_due"] > 0 else 0.0

        # Sort ascending by discharge year, placing unspecified (0/NULL) last
        grand_rem = round(sum(y["total_remaining"] for y in yearly_map.values()), 2)
        yearly = sorted(
            yearly_map.values(),
            key=lambda x: (1 if not x["year"] else 0, x["year"] or 0),
        )
        for item in yearly:
            mrn_set = item.pop("mrns", set())
            item["unique_patients"] = len(mrn_set)
            item["collection_rate"] = round((item["total_collected"] / item["total_due"]) * 100, 1) if item["total_due"] > 0 else 0.0
            item["remaining_share_pct"] = round((item["total_remaining"] / grand_rem) * 100, 1) if grand_rem > 0 else 0.0

        duplicates = sorted(dup_map.values(), key=lambda x: x["total_remaining"], reverse=True)

        # Top 10 highest remaining debt cases (for priority follow-up widget)
        top_remaining = sorted(
            [r for r in rows if _safe_float(r.get("remaining_amount")) > 0],
            key=lambda x: _safe_float(x.get("remaining_amount")),
            reverse=True,
        )[:10]
        top_remaining_out = [
            {
                "id": r["id"],
                "mrn": r.get("mrn") or "",
                "eps": r.get("eps") or "",
                "patient_name": r.get("patient_name") or "-",
                "category": (r.get("category") or "تعهدات").strip(),
                "remaining_amount": round(_safe_float(r.get("remaining_amount")), 2),
                "bal_to_be_paid": round(_safe_float(r.get("bal_to_be_paid")), 2),
            }
            for r in top_remaining
        ]

        # Summary by dynamic categories table
        cat_meta_rows = _load_categories_meta(conn)
        cat_map = {
            cm["name"]: {
                "category": cm["name"],
                "bg_color": cm["bg_color"],
                "border_color": cm["border_color"],
                "count": 0,
                "total_due": 0.0,
                "total_collected": 0.0,
                "total_remaining": 0.0,
            }
            for cm in cat_meta_rows
        }
        for r in rows:
            c_name = (r.get("category") or "تعهدات").strip() or "تعهدات"
            if c_name not in cat_map:
                cat_map[c_name] = {
                    "category": c_name,
                    "bg_color": "#f8fafc",
                    "border_color": "#64748b",
                    "count": 0,
                    "total_due": 0.0,
                    "total_collected": 0.0,
                    "total_remaining": 0.0,
                }
            cm = cat_map[c_name]
            cm["count"] += 1
            cm["total_due"] = round(cm["total_due"] + _safe_float(r.get("bal_to_be_paid")), 2)
            cm["total_collected"] = round(cm["total_collected"] + _safe_float(r.get("collected_amount")), 2)
            cm["total_remaining"] = round(cm["total_remaining"] + _safe_float(r.get("remaining_amount")), 2)

        return {
            "monthly": monthly if can_view_reports else [],
            "yearly": yearly if can_view_reports else [],
            "by_status": list(status_map.values()),
            "by_category": list(cat_map.values()),
            "top_remaining": top_remaining_out,
            "duplicates": duplicates,
        }
    finally:
        conn.close()


@app.get("/api/cases/{case_id}")
def get_case_detail(case_id: int, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT
                c.*,
                (SELECT COUNT(*) FROM cases WHERE mrn = c.mrn AND is_deleted = 0) AS mrn_count,
                (SELECT ROUND(SUM(bal_to_be_paid), 2) FROM cases WHERE mrn = c.mrn AND is_deleted = 0) AS mrn_total_bal,
                (SELECT ROUND(SUM(collected_amount), 2) FROM cases WHERE mrn = c.mrn AND is_deleted = 0) AS mrn_total_collected,
                (SELECT ROUND(SUM(remaining_amount), 2) FROM cases WHERE mrn = c.mrn AND is_deleted = 0) AS mrn_total_remaining
            FROM cases c
            WHERE c.id = ?
            """,
            (case_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="الحالة غير موجودة")

        related = [
            dict(r)
            for r in conn.execute(
                "SELECT id, mrn, eps, adm_date, disch_date, bal_to_be_paid, collected_amount, remaining_amount, followup_status FROM cases WHERE mrn = ? AND is_deleted = 0 ORDER BY disch_date DESC",
                (row["mrn"],),
            ).fetchall()
        ]
        logs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM audit_logs WHERE case_id = ? ORDER BY id DESC LIMIT 100",
                (case_id,),
            ).fetchall()
        ]
        attachments = _list_case_attachments(conn, case_id)
        return {"case": dict(row), "related_cases": related, "audit_logs": logs, "attachments": attachments}
    finally:
        conn.close()


def _compute_missing_fields(
    mrn: Optional[str],
    eps: Optional[str],
    patient_name: str,
    adm_date: Optional[str],
    disch_date: Optional[str],
    parse_failed: bool,
    bal: float,
    is_total_row: int = 0,
):
    if is_total_row:
        return "", 0
    missing = []
    if not mrn:
        missing.append("mrn")
    if not eps:
        missing.append("eps")
    if not (patient_name or "").strip():
        missing.append("patient_name")
    if not adm_date or not disch_date:
        missing.append("date")
    if parse_failed:
        missing.append("date_review")
    if bal <= 0:
        missing.append("amount")
    return ",".join(missing), (1 if missing else 0)


@app.post("/api/cases")
def create_case_manual(
    payload: CaseCreateRequest,
    user: dict = Depends(require_permission("can_add_manual_case", "ليس لديك صلاحية لإضافة حالة يدوياً")),
):
    mrn = (payload.mrn or "").strip() or None
    eps = (payload.eps or "").strip() or None
    patient_name = (payload.patient_name or "").strip()
    category = (payload.category or "تعهدات").strip() or "تعهدات"
    status_val = payload.followup_status if payload.followup_status in FOLLOWUP_STATUSES else "قيد المتابعة"
    bal = round(_safe_float(payload.bal_to_be_paid), 2)
    collected = round(_safe_float(payload.collected_amount), 2)
    if collected > bal:
        raise HTTPException(
            status_code=400,
            detail=f"المبلغ المحصّل ({collected:,.2f}) لا يمكن أن يتجاوز المبلغ المستحق ({bal:,.2f})",
        )
    remaining = round(bal - collected, 2)

    d_info = resolve_date_pair(payload.adm_date or "", payload.disch_date or "")
    if d_info["parse_failed"]:
        status_val = "تحتاج مراجعة تاريخ"

    missing_str, has_missing = _compute_missing_fields(
        mrn, eps, patient_name, d_info["adm_date"], d_info["disch_date"], d_info["parse_failed"], bal, 0
    )

    conn = get_db()
    try:
        if mrn and eps:
            dup = conn.execute(
                "SELECT id FROM cases WHERE mrn = ? AND eps = ? AND is_total_row = 0 AND is_deleted = 0",
                (mrn, eps),
            ).fetchone()
            if dup:
                raise HTTPException(
                    status_code=400,
                    detail=f"توجد حالة مسجلة مسبقاً بنفس المفتاح (MRN={mrn}, EPS={eps})",
                )
        ts = now_str()
        cur = conn.execute(
            """
            INSERT INTO cases (
                mrn, eps, patient_name,
                adm_date, disch_date, raw_adm_date, raw_disch_date,
                date_fixed, date_fix_note, los_days,
                disch_year, disch_month,
                bal_to_be_paid, raw_amount, category, raw_data,
                missing_fields, has_missing_data, is_total_row,
                followup_status, collected_amount, remaining_amount,
                last_contact_date, next_followup_date, assigned_to, notes, phone,
                is_deleted, source_file, created_at, updated_at, updated_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'إدخال يدوي', ?, ?, ?)
            """,
            (
                mrn,
                eps,
                patient_name,
                d_info["adm_date"],
                d_info["disch_date"],
                d_info["raw_adm_date"],
                d_info["raw_disch_date"],
                d_info["date_fixed"],
                d_info["date_fix_note"],
                d_info["los_days"],
                d_info["disch_year"],
                d_info["disch_month"],
                bal,
                str(bal),
                category,
                missing_str,
                has_missing,
                status_val,
                collected,
                remaining,
                (payload.last_contact_date or "").strip(),
                (payload.next_followup_date or "").strip(),
                (payload.assigned_to or "").strip(),
                (payload.notes or "").strip(),
                (payload.phone or "").strip(),
                ts,
                ts,
                user["username"],
            ),
        )
        new_id = cur.lastrowid
        log_audit(
            conn,
            action="إضافة حالة يدوياً",
            category="followup",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم إضافة حالة جديدة: MRN={mrn or '-'} | EPS={eps or '-'} | المريض={patient_name or '-'} | المستحق={bal:,.2f}",
            case_id=new_id,
            mrn=mrn or "",
            eps=eps or "",
        )
        conn.commit()
        created = conn.execute("SELECT * FROM cases WHERE id = ?", (new_id,)).fetchone()
        return {"ok": True, "case": _sanitize_row(created)}
    finally:
        conn.close()


@app.put("/api/cases/{case_id}/followup")
def update_followup(
    case_id: int,
    payload: CaseFollowupUpdate,
    user: dict = Depends(require_permission("can_edit_followup", "ليس لديك صلاحية لتعديل بيانات المتابعة")),
):
    if payload.followup_status not in FOLLOWUP_STATUSES:
        raise HTTPException(status_code=400, detail="حالة المتابعة غير صالحة")

    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM cases WHERE id = ? AND is_deleted = 0", (case_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="الحالة غير موجودة")

        # Core fields (editable to complete missing data)
        old_mrn = row["mrn"]
        old_eps = row["eps"]
        old_name = (row["patient_name"] or "").strip()
        old_adm = row["adm_date"]
        old_disch = row["disch_date"]
        old_bal = round(_safe_float(row["bal_to_be_paid"]), 2)

        new_mrn = old_mrn if payload.mrn is None else ((payload.mrn or "").strip() or None)
        new_eps = old_eps if payload.eps is None else ((payload.eps or "").strip() or None)
        new_name = old_name if payload.patient_name is None else (payload.patient_name or "").strip()
        new_bal = old_bal if payload.bal_to_be_paid is None else round(_safe_float(payload.bal_to_be_paid), 2)

        # Ensure updated (MRN, EPS) doesn't collide with another existing case
        if new_mrn and new_eps and not int(row["is_total_row"] or 0):
            if new_mrn != old_mrn or new_eps != old_eps:
                dup = conn.execute(
                    "SELECT id FROM cases WHERE mrn = ? AND eps = ? AND id != ? AND is_total_row = 0",
                    (new_mrn, new_eps, case_id),
                ).fetchone()
                if dup:
                    raise HTTPException(
                        status_code=400,
                        detail=f"يوجد سجل آخر مسجل بنفس المفتاح (MRN={new_mrn}, EPS={new_eps})",
                    )

        # Date handling (supports Gregorian or Hijri input)
        if payload.adm_date is not None or payload.disch_date is not None:
            adm_in = old_adm if payload.adm_date is None else payload.adm_date.strip()
            disch_in = old_disch if payload.disch_date is None else payload.disch_date.strip()
            d_info = resolve_date_pair(adm_in, disch_in)
            new_adm = d_info["adm_date"]
            new_disch = d_info["disch_date"]
            new_raw_adm = d_info["raw_adm_date"]
            new_raw_disch = d_info["raw_disch_date"]
            new_los = d_info["los_days"]
            new_year = d_info["disch_year"]
            new_month = d_info["disch_month"]
            new_date_fixed = d_info["date_fixed"]
            new_date_note = d_info["date_fix_note"]
            date_failed = d_info["parse_failed"]
        else:
            new_adm, new_disch = old_adm, old_disch
            new_raw_adm, new_raw_disch = row["raw_adm_date"], row["raw_disch_date"]
            new_los = row["los_days"]
            new_year, new_month = row["disch_year"], row["disch_month"]
            new_date_fixed, new_date_note = row["date_fixed"], row["date_fix_note"]
            date_failed = False

        old_collected = round(_safe_float(row["collected_amount"]), 2)
        old_remaining = round(_safe_float(row["remaining_amount"]), 2)
        old_discount = round(_safe_float(row["discount"] if "discount" in row.keys() else 0.0), 2)
        incremental_mode = (payload.new_paid is not None) or (payload.new_remaining is not None)
        disc_delta = 0.0

        if incremental_mode:
            np_val = round(_safe_float(payload.new_paid or 0.0), 2)
            nr_val = old_remaining if payload.new_remaining is None else round(_safe_float(payload.new_remaining), 2)
            if old_remaining < 0 and abs(np_val) < 0.005 and abs(nr_val - old_remaining) < 0.005:
                disc_delta = 0.0
            else:
                disc_delta = round(old_remaining - np_val - nr_val, 2)
            if abs(disc_delta) < 0.005:
                disc_delta = 0.0
            new_collected = round(old_collected + np_val, 2)
            new_remaining = nr_val
            new_discount = round(old_discount + disc_delta, 2)
            amount_delta = np_val

            amounts_changed = (
                abs(new_bal - old_bal) >= 0.005
                or abs(np_val) >= 0.005
                or abs(nr_val - old_remaining) >= 0.005
                or abs(disc_delta) >= 0.005
            )
            if amounts_changed and not user["permissions"].get("can_edit_amounts", False):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="ليس لديك صلاحية تعديل المبالغ المالية",
                )
            if disc_delta < -0.005:
                raise HTTPException(
                    status_code=400,
                    detail="المبلغ المدخل أكبر من الرصيد المتبقي قبل المتابعة",
                )
        else:
            new_collected = round(_safe_float(payload.collected_amount), 2)
            if payload.remaining_amount is not None:
                new_remaining = round(_safe_float(payload.remaining_amount), 2)
                new_discount = round(new_bal - new_collected - new_remaining, 2)
            else:
                new_discount = old_discount
                new_remaining = round(new_bal - new_collected - new_discount, 2)

            if abs(new_discount) < 0.005:
                new_discount = 0.0
            disc_delta = round(new_discount - old_discount, 2)

            amounts_changed = (
                abs(new_bal - old_bal) >= 0.005
                or abs(new_collected - old_collected) >= 0.005
                or abs(new_remaining - old_remaining) >= 0.005
                or abs(new_discount - old_discount) >= 0.005
            )
            if amounts_changed and not user["permissions"].get("can_edit_amounts", False):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="ليس لديك صلاحية تعديل المبالغ المالية",
                )
            if new_discount < -0.005:
                raise HTTPException(
                    status_code=400,
                    detail="مجموع المحصّل والمتبقي أكبر من المستحق الأصلي",
                )
            if new_collected > new_bal + 0.005:
                raise HTTPException(
                    status_code=400,
                    detail=f"المبلغ المحصّل ({new_collected:,.2f}) لا يمكن أن يتجاوز المبلغ المستحق ({new_bal:,.2f})",
                )
            amount_delta = round(new_collected - old_collected, 2)
        new_status = payload.followup_status
        if not date_failed and new_status == "تحتاج مراجعة تاريخ" and (new_adm or new_disch):
            new_status = "قيد المتابعة"
        elif date_failed and not int(row["is_total_row"] or 0):
            new_status = "تحتاج مراجعة تاريخ"

        old_status = row["followup_status"]
        old_cat = (row["category"] or "تعهدات").strip()
        new_cat = (payload.category.strip() if payload.category is not None and payload.category.strip() else old_cat)
        if new_cat != old_cat and not user["permissions"].get("can_edit_category", False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="ليس لديك صلاحية لتعديل التصنيف",
            )
        old_phone = (row["phone"] if "phone" in row.keys() and row["phone"] else "").strip()
        new_phone = old_phone if payload.phone is None else (payload.phone or "").strip()
        old_notes = (row["notes"] or "").strip()
        new_notes = (payload.notes or "").strip()
        missing_str, has_missing = _compute_missing_fields(
            new_mrn, new_eps, new_name, new_adm, new_disch, date_failed, new_bal, int(row["is_total_row"] or 0)
        )
        ts = now_str()

        conn.execute(
            """
            UPDATE cases
            SET mrn = ?,
                eps = ?,
                patient_name = ?,
                adm_date = ?,
                disch_date = ?,
                raw_adm_date = ?,
                raw_disch_date = ?,
                los_days = ?,
                disch_year = ?,
                disch_month = ?,
                date_fixed = ?,
                date_fix_note = ?,
                bal_to_be_paid = ?,
                raw_amount = ?,
                followup_status = ?,
                collected_amount = ?,
                remaining_amount = ?,
                discount = ?,
                last_contact_date = ?,
                next_followup_date = ?,
                assigned_to = ?,
                notes = ?,
                phone = ?,
                category = ?,
                missing_fields = ?,
                has_missing_data = ?,
                updated_at = ?,
                updated_by = ?
            WHERE id = ?
            """,
            (
                new_mrn,
                new_eps,
                new_name,
                new_adm,
                new_disch,
                new_raw_adm,
                new_raw_disch,
                new_los,
                new_year,
                new_month,
                new_date_fixed,
                new_date_note,
                new_bal,
                str(new_bal),
                new_status,
                new_collected,
                new_remaining,
                new_discount,
                (payload.last_contact_date or "").strip(),
                (payload.next_followup_date or "").strip(),
                (payload.assigned_to or "").strip(),
                new_notes,
                new_phone,
                new_cat,
                missing_str,
                has_missing,
                ts,
                user["username"],
                case_id,
            ),
        )

        changes = []
        if old_mrn != new_mrn:
            changes.append(f"MRN: {old_mrn or '(فارغ)'} ← {new_mrn or '(فارغ)'}")
        if old_eps != new_eps:
            changes.append(f"EPS: {old_eps or '(فارغ)'} ← {new_eps or '(فارغ)'}")
        if old_name != new_name:
            changes.append(f"الاسم: {old_name or '(فارغ)'} ← {new_name or '(فارغ)'}")
        if old_adm != new_adm:
            changes.append(f"الدخول: {old_adm or '(فارغ)'} ← {new_adm or '(فارغ)'}")
        if old_disch != new_disch:
            changes.append(f"الخروج: {old_disch or '(فارغ)'} ← {new_disch or '(فارغ)'}")
        if old_bal != new_bal:
            changes.append(f"المستحق: {old_bal:,.2f} ← {new_bal:,.2f}")
        if old_status != new_status:
            changes.append(f"الحالة: {old_status} ← {new_status}")
        if old_cat != new_cat:
            changes.append(f"التصنيف: {old_cat} ← {new_cat}")
        if incremental_mode and (amount_delta != 0 or abs(disc_delta) >= 0.005 or abs(new_remaining - old_remaining) >= 0.005):
            action_label = "تسجيل سداد/خصم" if (amount_delta > 0 or disc_delta > 0) else "تعديل المتبقي/الخصم"
            changes.append(f"المتبقي السابق: {old_remaining:,.2f}")
            changes.append(f"دفعة جديدة: {amount_delta:,.2f}")
            changes.append(f"المتبقي الجديد: {new_remaining:,.2f}")
            if abs(disc_delta) >= 0.005:
                changes.append(f"خصم جديد: {disc_delta:,.2f} (إجمالي الخصومات: {new_discount:,.2f})")
            changes.append(f"إجمالي المحصّل: {old_collected:,.2f} ← {new_collected:,.2f}")
        elif amount_delta != 0:
            action_label = "تسجيل سداد" if amount_delta > 0 else "تعديل مبلغ محصّل"
            changes.append(f"المحصّل: {old_collected:,.2f} ← {new_collected:,.2f} (الفرق: {amount_delta:+,.2f})")
            if abs(new_remaining - old_remaining) >= 0.005:
                changes.append(f"المتبقي في السيستم: {old_remaining:,.2f} ← {new_remaining:,.2f}")
            if abs(new_discount - old_discount) >= 0.005:
                changes.append(f"الخصم: {old_discount:,.2f} ← {new_discount:,.2f}")
        elif abs(new_discount - old_discount) >= 0.005 or abs(new_remaining - old_remaining) >= 0.005:
            action_label = "تعديل المتبقي/الخصم"
            if abs(new_remaining - old_remaining) >= 0.005:
                changes.append(f"المتبقي في السيستم: {old_remaining:,.2f} ← {new_remaining:,.2f}")
            if abs(new_discount - old_discount) >= 0.005:
                changes.append(f"الخصم: {old_discount:,.2f} ← {new_discount:,.2f}")
        elif old_mrn != new_mrn or old_eps != new_eps or old_name != new_name or old_adm != new_adm or old_disch != new_disch or old_bal != new_bal:
            action_label = "تعديل/استكمال بيانات الحالة"
        elif old_cat != new_cat:
            action_label = "تغيير التصنيف"
        else:
            action_label = "تحديث حالة متابعة"
        if (payload.last_contact_date or "").strip() != (row["last_contact_date"] or ""):
            changes.append(f"آخر تواصل: {payload.last_contact_date}")
        if (payload.next_followup_date or "").strip() != (row["next_followup_date"] or ""):
            changes.append(f"المتابعة القادمة: {payload.next_followup_date}")
        if (payload.assigned_to or "").strip() != (row["assigned_to"] or ""):
            changes.append(f"المسؤول: {payload.assigned_to}")
        if old_notes != new_notes:
            changes.append(f"الملاحظات: {new_notes if new_notes else '(فارغ)'}")
        if old_phone != new_phone:
            changes.append(f"رقم الجوال: {old_phone or '(فارغ)'} ← {new_phone or '(فارغ)'}")

        log_audit(
            conn,
            action=action_label,
            category="payment" if amount_delta != 0 else "followup",
            username=user["username"],
            display_name=user["display_name"],
            details=" | ".join(changes) if changes else "تم حفظ بيانات المتابعة",
            case_id=case_id,
            mrn=new_mrn or "",
            eps=new_eps or "",
            amount_delta=amount_delta if amount_delta != 0 else None,
            old_value=f"{old_status} | {old_cat} | {old_bal:.2f} | {old_collected:.2f} | {old_remaining:.2f} | خصم: {old_discount:.2f}",
            new_value=f"{new_status} | {new_cat} | {new_bal:.2f} | {new_collected:.2f} | {new_remaining:.2f} | خصم: {new_discount:.2f}",
        )
        conn.commit()

        updated = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return {"ok": True, "case": _sanitize_row(updated)}
    finally:
        conn.close()


@app.get("/api/cases/{case_id}/discount-attachment")
def get_discount_attachment(
    case_id: int,
    download: bool = Query(False),
    user: dict = Depends(get_current_user),
):
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT discount_attachment_path, discount_attachment_name FROM cases WHERE id = ?",
            (case_id,),
        ).fetchone()
        if not row or not row["discount_attachment_path"]:
            raise HTTPException(status_code=404, detail="لا يوجد مرفق ورقة خصم لهذه الحالة")
        rel_path = row["discount_attachment_path"]
        file_path = (DISCOUNT_SCANS_DIR / Path(rel_path).name).resolve()
        if file_path.parent != DISCOUNT_SCANS_DIR.resolve() or not file_path.exists():
            raise HTTPException(status_code=404, detail="ملف مرفق ورقة الخصم غير موجود على القرص")
        ext = file_path.suffix.lower()
        media_map = {
            ".pdf": "application/pdf",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
        }
        media_type = media_map.get(ext, "application/octet-stream")
        orig_name = row["discount_attachment_name"] or file_path.name
        disposition = "attachment" if download else "inline"
        return FileResponse(
            path=str(file_path),
            media_type=media_type,
            headers={"Content-Disposition": f'{disposition}; filename="{file_path.name}"'},
        )
    finally:
        conn.close()


def _safe_mrn_tag(mrn: Optional[str]) -> str:
    raw = (mrn or "NO_MRN").strip()
    cleaned = "".join(ch for ch in raw if ch.isalnum() or ch in ("-", "_"))
    return cleaned or "NO_MRN"


def _list_case_attachments(conn, case_id: int) -> list:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM case_attachments WHERE case_id = ? ORDER BY id DESC",
            (case_id,),
        ).fetchall()
    ]


def _sync_legacy_attachment_cols(conn, case_id: int) -> None:
    latest = conn.execute(
        "SELECT * FROM case_attachments WHERE case_id = ? ORDER BY id DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    if latest:
        conn.execute(
            """
            UPDATE cases
            SET discount_attachment_path = ?,
                discount_attachment_name = ?,
                discount_attachment_uploaded_at = ?,
                discount_attachment_uploaded_by = ?
            WHERE id = ?
            """,
            (latest["file_path"], latest["file_name"], latest["uploaded_at"], latest["uploaded_by"], case_id),
        )
    else:
        conn.execute(
            """
            UPDATE cases
            SET discount_attachment_path = NULL,
                discount_attachment_name = NULL,
                discount_attachment_uploaded_at = NULL,
                discount_attachment_uploaded_by = NULL
            WHERE id = ?
            """,
            (case_id,),
        )


@app.get("/api/cases/{case_id}/attachments")
def list_case_attachments_endpoint(
    case_id: int,
    user: dict = Depends(get_current_user),
):
    conn = get_db()
    try:
        return {"attachments": _list_case_attachments(conn, case_id)}
    finally:
        conn.close()


@app.get("/api/attachments/{attachment_id}")
def get_attachment_by_id(
    attachment_id: int,
    download: bool = Query(False),
    user: dict = Depends(get_current_user),
):
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT * FROM case_attachments WHERE id = ?",
            (attachment_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="المرفق غير موجود")
        file_path = (DISCOUNT_SCANS_DIR / Path(row["file_path"]).name).resolve()
        if file_path.parent != DISCOUNT_SCANS_DIR.resolve() or not file_path.exists():
            raise HTTPException(status_code=404, detail="ملف المرفق غير موجود على القرص")
        ext = file_path.suffix.lower()
        media_map = {
            ".pdf": "application/pdf",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
        }
        media_type = media_map.get(ext, "application/octet-stream")
        disposition = "attachment" if download else "inline"
        return FileResponse(
            path=str(file_path),
            media_type=media_type,
            headers={"Content-Disposition": f'{disposition}; filename="{file_path.name}"'},
        )
    finally:
        conn.close()


@app.post("/api/cases/{case_id}/attachments")
async def upload_multiple_attachments(
    case_id: int,
    files: List[UploadFile] = File(...),
    user: dict = Depends(get_current_user),
):
    if not (user["role"] == "admin" or user["permissions"].get("can_edit_amounts", False)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ليس لديك صلاحية إرفاق أوراق الخصم",
        )
    if not files:
        raise HTTPException(status_code=400, detail="لم يتم اختيار أي ملف")

    conn = get_db()
    try:
        row = conn.execute("SELECT id, mrn, eps FROM cases WHERE id = ? AND is_deleted = 0", (case_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="الحالة غير موجودة")

        DISCOUNT_SCANS_DIR.mkdir(parents=True, exist_ok=True)
        added = []
        ts = now_str()
        ts_file = datetime.now().strftime("%Y%m%d_%H%M%S")

        for upload in files:
            orig_name = (upload.filename or "attachment").strip()
            ext = Path(orig_name).suffix.lower()
            if ext not in (".pdf", ".jpg", ".jpeg", ".png"):
                raise HTTPException(
                    status_code=400,
                    detail=f"صيغة الملف غير مدعومة ({orig_name}). المسموح: PDF أو JPG أو PNG فقط",
                )
            content = await upload.read()
            if not content:
                raise HTTPException(status_code=400, detail=f"الملف فارغ ({orig_name})")
            if len(content) > 15 * 1024 * 1024:
                raise HTTPException(status_code=400, detail=f"حجم الملف يتجاوز 15 ميجابايت ({orig_name})")

            uid = uuid.uuid4().hex[:8]
            saved_name = f"MRN_{_safe_mrn_tag(row['mrn'])}_CASE_{case_id}_{ts_file}_{uid}{ext}"
            saved_path = (DISCOUNT_SCANS_DIR / saved_name).resolve()
            saved_path.write_bytes(content)

            f_type = "pdf" if ext == ".pdf" else "image"
            cur = conn.execute(
                """
                INSERT INTO case_attachments (case_id, file_path, file_name, file_type, source, uploaded_by, uploaded_at)
                VALUES (?, ?, ?, ?, 'upload', ?, ?)
                """,
                (case_id, saved_name, orig_name, f_type, user["username"], ts),
            )
            added.append({"id": cur.lastrowid, "file_name": orig_name, "file_path": saved_name, "file_type": f_type})
            log_audit(
                conn,
                action="رفع مرفق ورقة الخصم",
                category="followup",
                username=user["username"],
                display_name=user["display_name"],
                case_id=case_id,
                mrn=row["mrn"] or "",
                eps=row["eps"] or "",
                details=f"تم رفع مرفق: {orig_name} ({saved_name})",
            )

        _sync_legacy_attachment_cols(conn, case_id)
        conn.execute("UPDATE cases SET updated_at = ?, updated_by = ? WHERE id = ?", (ts, user["username"], case_id))
        conn.commit()

        updated = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return {
            "ok": True,
            "added": added,
            "attachments": _list_case_attachments(conn, case_id),
            "case": _sanitize_row(updated),
        }
    finally:
        conn.close()


@app.delete("/api/attachments/{attachment_id}")
def delete_attachment_by_id(
    attachment_id: int,
    user: dict = Depends(get_current_user),
):
    if not (user["role"] == "admin" or user["permissions"].get("can_edit_amounts", False)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ليس لديك صلاحية حذف المرفق",
        )
    conn = get_db()
    try:
        att = conn.execute("SELECT * FROM case_attachments WHERE id = ?", (attachment_id,)).fetchone()
        if not att:
            raise HTTPException(status_code=404, detail="المرفق غير موجود")
        case_id = att["case_id"]
        row = conn.execute("SELECT mrn, eps FROM cases WHERE id = ?", (case_id,)).fetchone()

        f_path = (DISCOUNT_SCANS_DIR / Path(att["file_path"]).name).resolve()
        if f_path.parent == DISCOUNT_SCANS_DIR.resolve() and f_path.exists():
            try:
                f_path.unlink()
            except OSError:
                pass

        conn.execute("DELETE FROM case_attachments WHERE id = ?", (attachment_id,))
        _sync_legacy_attachment_cols(conn, case_id)
        ts = now_str()
        conn.execute("UPDATE cases SET updated_at = ?, updated_by = ? WHERE id = ?", (ts, user["username"], case_id))
        log_audit(
            conn,
            action="حذف مرفق ورقة الخصم",
            category="followup",
            username=user["username"],
            display_name=user["display_name"],
            case_id=case_id,
            mrn=(row["mrn"] if row else "") or "",
            eps=(row["eps"] if row else "") or "",
            details=f"تم حذف مرفق ورقة الخصم: {att['file_name']}",
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return {
            "ok": True,
            "attachments": _list_case_attachments(conn, case_id),
            "case": _sanitize_row(updated),
        }
    finally:
        conn.close()


@app.post("/api/cases/{case_id}/discount-attachment")
async def upload_discount_attachment(
    case_id: int,
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
):
    res = await upload_multiple_attachments(case_id=case_id, files=[file], user=user)
    return res


@app.post("/api/cases/{case_id}/scan-discount")
def scan_discount_attachment(
    case_id: int,
    user: dict = Depends(get_current_user),
):
    if not (user["role"] == "admin" or user["permissions"].get("can_edit_amounts", False)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ليس لديك صلاحية سحب ورقة الخصم من السكانر",
        )
    conn = get_db()
    try:
        row = conn.execute("SELECT id, mrn, eps FROM cases WHERE id = ? AND is_deleted = 0", (case_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="الحالة غير موجودة")

        ts_file = datetime.now().strftime("%Y%m%d_%H%M%S")
        uid = uuid.uuid4().hex[:8]
        saved_name = f"MRN_{_safe_mrn_tag(row['mrn'])}_CASE_{case_id}_{ts_file}_{uid}.jpg"
        DISCOUNT_SCANS_DIR.mkdir(parents=True, exist_ok=True)
        saved_path = (DISCOUNT_SCANS_DIR / saved_name).resolve()

        ok, msg = scan_from_wia(saved_path, preferred_names=("fi-7160", "WIAfi-7160"), dpi=200)
        if not ok:
            if saved_path.exists():
                try:
                    saved_path.unlink()
                except OSError:
                    pass
            raise HTTPException(status_code=400, detail=msg)

        ts = now_str()
        display_file_name = f"ورقة_خصم_{_safe_mrn_tag(row['mrn'])}_{ts_file}.jpg"
        conn.execute(
            """
            INSERT INTO case_attachments (case_id, file_path, file_name, file_type, source, uploaded_by, uploaded_at)
            VALUES (?, ?, ?, 'image', 'scanner', ?, ?)
            """,
            (case_id, saved_name, display_file_name, user["username"], ts),
        )
        _sync_legacy_attachment_cols(conn, case_id)
        conn.execute("UPDATE cases SET updated_at = ?, updated_by = ? WHERE id = ?", (ts, user["username"], case_id))
        log_audit(
            conn,
            action="سحب ورقة الخصم من السكانر",
            category="followup",
            username=user["username"],
            display_name=user["display_name"],
            case_id=case_id,
            mrn=row["mrn"] or "",
            eps=row["eps"] or "",
            details=f"تم المسح الضوئي من ({msg}) وحفظ الملف: {saved_name}",
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return {
            "ok": True,
            "device": msg,
            "attachments": _list_case_attachments(conn, case_id),
            "case": _sanitize_row(updated),
        }
    finally:
        conn.close()


@app.delete("/api/cases/{case_id}/discount-attachment")
def delete_discount_attachment(
    case_id: int,
    user: dict = Depends(get_current_user),
):
    if not (user["role"] == "admin" or user["permissions"].get("can_edit_amounts", False)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ليس لديك صلاحية حذف مرفق ورقة الخصم",
        )
    conn = get_db()
    try:
        latest = conn.execute(
            "SELECT id FROM case_attachments WHERE case_id = ? ORDER BY id DESC LIMIT 1",
            (case_id,),
        ).fetchone()
    finally:
        conn.close()
    if not latest:
        raise HTTPException(status_code=404, detail="لا يوجد مرفق لحذفه")
    return delete_attachment_by_id(attachment_id=latest["id"], user=user)


@app.patch("/api/cases/{case_id}/quick")
def quick_update_case(
    case_id: int,
    payload: CaseQuickUpdate,
    user: dict = Depends(get_current_user),
):
    if payload.category is not None and not user["permissions"].get("can_edit_category", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ليس لديك صلاحية لتعديل التصنيف",
        )
    if (payload.notes is not None or payload.phone is not None) and not user["permissions"].get("can_edit_followup", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ليس لديك صلاحية لتعديل بيانات المتابعة",
        )

    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM cases WHERE id = ? AND is_deleted = 0", (case_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="الحالة غير موجودة")

        old_notes = (row["notes"] or "").strip()
        old_phone = (row["phone"] if "phone" in row.keys() and row["phone"] else "").strip()
        old_cat = (row["category"] or "تعهدات").strip()
        new_notes = old_notes if payload.notes is None else payload.notes.strip()
        new_phone = old_phone if payload.phone is None else payload.phone.strip()
        new_cat = old_cat if payload.category is None else (payload.category.strip() or "تعهدات")

        changes = []
        old_vals = []
        new_vals = []
        action_label = "تحديث سريع"
        if old_cat != new_cat:
            if not user["permissions"].get("can_edit_category", False):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="ليس لديك صلاحية لتعديل التصنيف")
            action_label = "تغيير التصنيف"
            changes.append(f"التصنيف: {old_cat} ← {new_cat}")
            old_vals.append(old_cat)
            new_vals.append(new_cat)
        if old_notes != new_notes:
            if action_label == "تحديث سريع":
                action_label = "تحديث الملاحظات"
            changes.append(f"الملاحظات: {old_notes or '(فارغ)'} ← {new_notes or '(فارغ)'}")
            old_vals.append(old_notes)
            new_vals.append(new_notes)
        if old_phone != new_phone:
            if action_label == "تحديث سريع":
                action_label = "تحديث رقم الجوال"
            changes.append(f"رقم الجوال: {old_phone or '(فارغ)'} ← {new_phone or '(فارغ)'}")
            old_vals.append(old_phone)
            new_vals.append(new_phone)

        if not changes:
            return {"ok": True, "case": _sanitize_row(row), "changed": False}

        ts = now_str()
        conn.execute(
            """
            UPDATE cases
            SET notes = ?, phone = ?, category = ?, updated_at = ?, updated_by = ?
            WHERE id = ?
            """,
            (new_notes, new_phone, new_cat, ts, user["username"], case_id),
        )
        log_audit(
            conn,
            action=action_label,
            category="followup",
            username=user["username"],
            display_name=user["display_name"],
            details=" | ".join(changes),
            case_id=case_id,
            mrn=row["mrn"] or "",
            eps=row["eps"] or "",
            old_value=" | ".join(old_vals),
            new_value=" | ".join(new_vals),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return {"ok": True, "case": _sanitize_row(updated), "changed": True}
    finally:
        conn.close()


@app.delete("/api/cases/reset-all")
def delete_all_cases_endpoint(
    confirm_text: str = Query("حذف"),
    create_backup: bool = Query(True),
    user: dict = Depends(require_admin),
):
    norm = (confirm_text or "").strip()
    if norm != "حذف" and norm.upper() != "DELETE":
        raise HTTPException(status_code=400, detail='يرجى كتابة كلمة "حذف" أو "DELETE" للتأكيد')
    result = reset_patient_data(
        username=user["username"],
        display_name=user["display_name"],
        make_backup=create_backup,
    )
    return {"ok": True, **result}


@app.delete("/api/cases/{case_id}")
def delete_case(case_id: int, user: dict = Depends(require_admin)):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="الحالة غير موجودة")
        ts = now_str()
        conn.execute(
            "UPDATE cases SET is_deleted = 1, deleted_at = ?, deleted_by = ? WHERE id = ?",
            (ts, user["username"], case_id),
        )
        log_audit(
            conn,
            action="حذف حالة",
            category="case",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم نقل الحالة MRN={row['mrn']} / EPS={row['eps']} ({row['patient_name']}) إلى المحذوفات",
            case_id=case_id,
            mrn=row["mrn"],
            eps=row["eps"],
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.post("/api/cases/{case_id}/restore")
def restore_case(case_id: int, user: dict = Depends(require_admin)):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="الحالة غير موجودة")
        conn.execute(
            "UPDATE cases SET is_deleted = 0, deleted_at = NULL, deleted_by = NULL WHERE id = ?",
            (case_id,),
        )
        log_audit(
            conn,
            action="استعادة حالة",
            category="case",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم استعادة الحالة MRN={row['mrn']} / EPS={row['eps']} ({row['patient_name']})",
            case_id=case_id,
            mrn=row["mrn"],
            eps=row["eps"],
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# ─── Import & Export ───────────────────────────────────────────────

@app.post("/api/import")
async def import_excel(
    file: UploadFile = File(...),
    user: dict = Depends(require_permission("can_import", "ليس لديك صلاحية لاستيراد ملفات Excel")),
):
    filename = file.filename or "import.xlsx"
    if Path(filename).suffix.lower() not in (".xlsx", ".xlsm", ".xls", ".csv"):
        raise HTTPException(status_code=400, detail="يرجى رفع ملف Excel (.xlsx / .xls) أو CSV")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="الملف المرفوع فارغ")

    conn = get_db()
    try:
        report = import_file_to_db(
            conn,
            content=content,
            filename=filename,
            username=user["username"],
            display_name=user["display_name"],
        )
        return {"ok": True, "report": report}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"خطأ أثناء قراءة الملف: {e}")
    finally:
        conn.close()


@app.get("/api/imports/history")
def import_history(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM import_batches ORDER BY id DESC LIMIT 50").fetchall()
        ]
        return {"batches": rows}
    finally:
        conn.close()


@app.get("/api/imports/last")
def get_last_import(user: dict = Depends(require_admin)):
    conn = get_db()
    try:
        batch = conn.execute(
            "SELECT * FROM import_logs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not batch:
            return {"has_last": False, "batch": None, "linked_cases_count": 0, "linked_total_amount": 0.0, "has_backup": False}

        stats = conn.execute(
            """
            SELECT COUNT(*) AS cnt, COALESCE(SUM(bal_to_be_paid), 0) AS total_bal
            FROM cases
            WHERE import_batch_id = ?
            """,
            (batch["id"],),
        ).fetchone()

        b_dict = dict(batch)
        backup_p = Path(b_dict.get("backup_path") or "") if b_dict.get("backup_path") else None
        has_backup = bool(backup_p and backup_p.exists() and backup_p.is_file())
        b_dict["backup_filename"] = backup_p.name if backup_p else ""

        return {
            "has_last": True,
            "batch": b_dict,
            "linked_cases_count": int(stats["cnt"] or 0),
            "linked_total_amount": round(_safe_float(stats["total_bal"]), 2),
            "has_backup": has_backup,
        }
    finally:
        conn.close()


@app.get("/api/imports/legacy-groups")
def list_legacy_import_groups(user: dict = Depends(require_admin)):
    """Groups cases without import_batch_id by source_file and minute (YYYY-MM-DD HH:MM)."""
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT
                COALESCE(NULLIF(TRIM(source_file), ''), 'غير معروف') AS source_file,
                substr(created_at, 1, 16) AS created_min,
                MIN(created_at) AS min_ts,
                MAX(created_at) AS max_ts,
                COUNT(*) AS cnt,
                ROUND(SUM(bal_to_be_paid), 2) AS total_bal
            FROM cases
            WHERE import_batch_id IS NULL AND is_deleted = 0
            GROUP BY COALESCE(NULLIF(TRIM(source_file), ''), 'غير معروف'), substr(created_at, 1, 16)
            ORDER BY max_ts DESC
            LIMIT 50
            """
        ).fetchall()
        return {"groups": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/imports/legacy-group/preview")
def preview_legacy_group(
    source_file: str = Query(...),
    created_min: str = Query(...),
    user: dict = Depends(require_admin),
):
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT id, mrn, eps, patient_name, bal_to_be_paid, created_at
            FROM cases
            WHERE import_batch_id IS NULL
              AND is_deleted = 0
              AND COALESCE(NULLIF(TRIM(source_file), ''), 'غير معروف') = ?
              AND substr(created_at, 1, 16) = ?
            ORDER BY id ASC
            LIMIT 10
            """,
            (source_file, created_min),
        ).fetchall()
        return {"samples": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.delete("/api/imports/legacy-group")
def delete_legacy_group(
    source_file: str = Query(...),
    created_min: str = Query(...),
    user: dict = Depends(require_admin),
):
    safety = create_backup(prefix="pre_undo_legacy")
    conn = get_db()
    try:
        cur = conn.execute(
            """
            DELETE FROM cases
            WHERE import_batch_id IS NULL
              AND is_deleted = 0
              AND COALESCE(NULLIF(TRIM(source_file), ''), 'غير معروف') = ?
              AND substr(created_at, 1, 16) = ?
            """,
            (source_file, created_min),
        )
        deleted_count = cur.rowcount
        log_audit(
            conn,
            action="حذف مجموعة استيراد سابقة",
            category="import",
            username=user["username"],
            display_name=user["display_name"],
            details=(
                f"تم حذف مجموعة غير مرتبطة بدفعة: {source_file} ({created_min}) | "
                f"عدد السجلات المحذوفة: {deleted_count} | نسخة أمان احترازية: {safety.name}"
            ),
        )
        conn.commit()
        return {
            "ok": True,
            "source_file": source_file,
            "created_min": created_min,
            "deleted_count": deleted_count,
            "safety_backup": safety.name,
        }
    finally:
        conn.close()


@app.delete("/api/imports/last")
def undo_last_import(
    mode: str = Query("delete_added"),
    user: dict = Depends(require_admin),
):
    conn = get_db()
    try:
        batch = conn.execute(
            "SELECT * FROM import_logs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail="لا توجد أي دفعة استيراد مسجلة للتراجع عنها")

        batch_id = batch["id"]
        filename = batch["filename"]
        backup_path_str = batch["backup_path"] or ""
    finally:
        conn.close()

    # Take an automatic precautionary safety backup BEFORE undoing
    safety = create_backup(prefix="pre_undo_import")

    if mode == "restore_backup":
        if not backup_path_str:
            raise HTTPException(status_code=400, detail="لا تتوفر نسخة احتياطية محفوظة قبل هذه الدفعة")
        backup_path = Path(backup_path_str)
        if not backup_path.exists():
            raise HTTPException(status_code=400, detail="ملف النسخة الاحتياطية لما قبل الاستيراد غير موجود")

        restore_backup_file(backup_path)
        conn = get_db()
        try:
            log_audit(
                conn,
                action="استعادة ما قبل آخر استيراد Excel",
                category="import",
                username=user["username"],
                display_name=user["display_name"],
                details=(
                    f"تم التراجع الكامل عن الملف: {filename} (دفعة #{batch_id}) "
                    f"باستعادة النسخة الاحتياطية: {backup_path.name} | نسخة أمان احترازية: {safety.name}"
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return {
            "ok": True,
            "mode": "restore_backup",
            "filename": filename,
            "deleted_count": 0,
            "restored_from": backup_path.name,
            "safety_backup": safety.name,
        }

    # Default mode: delete ONLY rows added by the last import_batch_id
    conn = get_db()
    try:
        cur = conn.execute("DELETE FROM cases WHERE import_batch_id = ?", (batch_id,))
        deleted_count = cur.rowcount
        conn.execute("DELETE FROM import_logs WHERE id = ?", (batch_id,))
        log_audit(
            conn,
            action="حذف آخر ملف Excel (Undo Import)",
            category="import",
            username=user["username"],
            display_name=user["display_name"],
            details=(
                f"تم حذف آخر ملف Excel: {filename} (دفعة #{batch_id}) | "
                f"السجلات المحذوفة: {deleted_count} | نسخة أمان احترازية: {safety.name}"
            ),
        )
        conn.commit()
        return {
            "ok": True,
            "mode": "delete_added",
            "filename": filename,
            "deleted_count": deleted_count,
            "safety_backup": safety.name,
        }
    finally:
        conn.close()


# ─── Reconciliation (Preview & Apply) ──────────────────────────────

@app.post("/api/reconcile/preview")
async def reconcile_preview_endpoint(
    file: UploadFile = File(...),
    user: dict = Depends(require_permission("can_import", "ليس لديك صلاحية لمطابقة الأرصدة")),
):
    if not user["permissions"].get("can_edit_amounts", False):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="ليس لديك صلاحية تعديل المبالغ المالية")
    filename = file.filename or "reconcile.xlsx"
    if Path(filename).suffix.lower() not in (".xlsx", ".xlsm", ".xls", ".csv"):
        raise HTTPException(status_code=400, detail="يرجى رفع ملف Excel (.xlsx / .xls) أو CSV")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="الملف المرفوع فارغ")

    conn = get_db()
    try:
        result = preview_reconciliation(conn, content=content, filename=filename)
        return {"ok": True, **result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"خطأ أثناء تحليل ملف المطابقة: {e}")
    finally:
        conn.close()


@app.post("/api/reconcile/apply")
def reconcile_apply_endpoint(
    payload: ReconcileApplyRequest,
    user: dict = Depends(require_permission("can_import", "ليس لديك صلاحية لاعتماد مطابقة الأرصدة")),
):
    if not user["permissions"].get("can_edit_amounts", False):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="ليس لديك صلاحية تعديل المبالغ المالية")
    conn = get_db()
    try:
        res = apply_reconciliation(
            conn,
            filename=payload.filename,
            items=payload.items,
            username=user["username"],
            display_name=user["display_name"],
        )
        return {"ok": True, **res}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"خطأ أثناء تطبيق المطابقة: {e}")
    finally:
        conn.close()


@app.get("/api/export/excel")
def export_excel(
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    category: Optional[str] = Query(None),
    followup_status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    duplicates_only: bool = Query(False),
    missing_only: bool = Query(False),
    sort_by: str = Query("remaining"),
    sort_dir: str = Query("desc"),
    user: dict = Depends(require_permission("can_export", "ليس لديك صلاحية لتصدير ملفات Excel")),
):
    conn = get_db()
    try:
        sql, params = _build_cases_query(
            year=year,
            month=month,
            category=category,
            followup_status=followup_status,
            search=search,
            duplicates_only=duplicates_only,
            missing_only=missing_only,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )
        rows = [_sanitize_row(r) for r in conn.execute(sql, params).fetchall()]
        cat_colors = {
            r["name"]: r["bg_color"]
            for r in conn.execute("SELECT name, bg_color FROM categories").fetchall()
        }
        xlsx_bytes = build_cases_excel(rows, category_colors=cat_colors)

        log_audit(
            conn,
            action="تصدير Excel",
            category="export",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم تصدير {len(rows)} حالة إلى ملف Excel",
        )
        conn.commit()

        fname = f"undertakings_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return StreamingResponse(
            iter([xlsx_bytes]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    finally:
        conn.close()


@app.get("/api/print/check")
def check_print_permission(user: dict = Depends(require_permission("can_print", "ليس لديك صلاحية لطباعة التقارير"))):
    conn = get_db()
    try:
        log_audit(
            conn,
            action="طباعة تقرير",
            category="print",
            username=user["username"],
            display_name=user["display_name"],
            details="تم فتح معاينة طباعة التقرير",
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# ─── Audit Log ─────────────────────────────────────────────────────

@app.get("/api/audit")
def list_audit_logs(
    limit: int = Query(200, ge=1, le=1000),
    category: Optional[str] = Query(None),
    username: Optional[str] = Query(None),
    user: dict = Depends(get_current_user),
):
    conn = get_db()
    try:
        where = []
        params: list = []
        if category:
            where.append("category = ?")
            params.append(category)
        if username:
            where.append("username LIKE ?")
            params.append(f"%{username.strip()}%")
        # Non-admins don't see system user-management internals
        if user["role"] != "admin":
            where.append("category IN ('followup', 'payment', 'import', 'export')")

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        params.append(limit)
        rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM audit_logs {where_sql} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        ]
        return {"logs": rows}
    finally:
        conn.close()


# ─── Backup & Restore (Admin Only) ─────────────────────────────────

@app.post("/api/backup/create")
def make_backup(user: dict = Depends(require_admin)):
    backup_path = create_backup(prefix="manual")
    conn = get_db()
    try:
        log_audit(
            conn,
            action="نسخ احتياطي",
            category="system",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم إنشاء نسخة احتياطية: {backup_path.name}",
        )
        conn.commit()
    finally:
        conn.close()
    return FileResponse(
        path=str(backup_path),
        media_type="application/octet-stream",
        filename=backup_path.name,
    )


@app.get("/api/backup/list")
def list_backups(user: dict = Depends(require_admin)):
    files = sorted(BACKUPS_DIR.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    return {
        "backups": [
            {
                "filename": f.name,
                "size_kb": round(f.stat().st_size / 1024, 1),
                "created_at": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            }
            for f in files[:30]
        ]
    }


@app.post("/api/backup/restore")
async def restore_backup(
    file: UploadFile = File(...),
    user: dict = Depends(require_admin),
):
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="ملف النسخة الاحتياطية فارغ")

    with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)

    try:
        safety = restore_backup_file(tmp_path)
        conn = get_db()
        try:
            log_audit(
                conn,
                action="استعادة نسخة احتياطية",
                category="system",
                username=user["username"],
                display_name=user["display_name"],
                details=f"تم استعادة قاعدة البيانات من {file.filename} (نسخة أمان سابقة: {safety.name})",
            )
            conn.commit()
        finally:
            conn.close()
        return {"ok": True, "safety_backup": safety.name}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"تعذر استعادة النسخة الاحتياطية: {e}")
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


@app.post("/api/admin/reset-data")
def admin_reset_data(payload: ResetDataRequest, user: dict = Depends(require_admin)):
    norm = payload.confirm_text.strip()
    if norm not in ("مسح", "حذف") and norm.upper() != "DELETE":
        raise HTTPException(status_code=400, detail='يرجى كتابة كلمة "حذف" أو "DELETE" للتأكيد')
    result = reset_patient_data(username=user["username"], display_name=user["display_name"], make_backup=True)
    return {"ok": True, **result}


def _get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


@app.get("/api/system/network-info")
def network_info(request: Request, user: dict = Depends(require_admin)):
    local_ip = _get_local_ip()
    port = request.url.port or SERVER_PORT
    return {
        "local_ip": local_ip,
        "port": port,
        "lan_url": f"http://{local_ip}:{port}",
        "localhost_url": f"http://127.0.0.1:{port}",
    }


@app.post("/api/cases/reprocess-dates")
def reprocess_dates_endpoint(user: dict = Depends(require_admin)):
    conn = get_db()
    try:
        res = reprocess_existing_dates(conn, username=user["username"], display_name=user["display_name"])
        return {"ok": True, **res}
    finally:
        conn.close()


# ─── Users Management (Admin Only) ─────────────────────────────────

@app.get("/api/users")
def list_users(user: dict = Depends(require_admin)):
    conn = get_db()
    try:
        rows = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
        active_sessions = conn.execute("SELECT COUNT(*) FROM sessions WHERE expires_at >= ?", (now_str(),)).fetchone()[0]
        return {"users": [serialize_user(r) for r in rows], "active_sessions": active_sessions}
    finally:
        conn.close()


@app.post("/api/users")
def create_user(payload: UserCreateRequest, user: dict = Depends(require_admin)):
    if payload.role not in ("admin", "collector", "readonly"):
        raise HTTPException(status_code=400, detail="الدور غير صالح")

    username = payload.username.strip()
    display_name = payload.display_name.strip()
    conn = get_db()
    try:
        exists = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if exists:
            raise HTTPException(status_code=400, detail="اسم المستخدم موجود بالفعل")

        ts = now_str()
        if payload.role == "admin":
            perms = (1, 1, 1, 1, 1, 1, 1, 1, 1, 1)
        elif payload.role == "readonly":
            perms = (0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        else:
            perms = (
                int(payload.can_import),
                int(payload.can_edit_followup),
                int(payload.can_edit_category),
                int(payload.can_manage_categories),
                int(payload.can_view_reports),
                int(payload.can_add_manual_case),
                int(payload.can_view_dashboard_kpis),
                int(payload.can_edit_amounts),
                int(payload.can_print),
                int(payload.can_export),
            )

        cur = conn.execute(
            """
            INSERT INTO users (
                username, display_name, password_hash, role, is_active,
                must_change_password, can_import, can_edit_followup,
                can_edit_category, can_manage_categories,
                can_view_reports, can_add_manual_case, can_view_dashboard_kpis, can_edit_amounts,
                can_print, can_export, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                username,
                display_name,
                hash_password(payload.password),
                payload.role,
                int(payload.is_active),
                *perms,
                ts,
                ts,
            ),
        )
        log_audit(
            conn,
            action="إضافة مستخدم",
            category="users",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم إضافة المستخدم: {username} ({display_name}) - الدور: {ROLE_LABELS[payload.role]}",
        )
        conn.commit()
        new_row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        return {"ok": True, "user": serialize_user(new_row)}
    finally:
        conn.close()


@app.put("/api/users/{target_id}")
def update_user(target_id: int, payload: UserUpdateRequest, user: dict = Depends(require_admin)):
    conn = get_db()
    try:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (target_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="المستخدم غير موجود")

        new_role = payload.role if payload.role is not None else target["role"]
        if new_role not in ("admin", "collector", "readonly"):
            raise HTTPException(status_code=400, detail="الدور غير صالح")

        new_active = int(payload.is_active) if payload.is_active is not None else target["is_active"]
        if target["username"].upper() == "HISHAM" and (new_active == 0 or new_role != "admin"):
            raise HTTPException(status_code=400, detail="لا يمكن إيقاف حساب المدير الرئيسي HISHAM أو تغيير دوره")

        new_name = payload.display_name.strip() if payload.display_name is not None else target["display_name"]
        if new_role == "admin":
            c_imp = c_edit = c_cat = c_mcat = c_rep = c_add = c_kpi = c_amt = c_prn = c_exp = 1
        elif new_role == "readonly":
            c_imp = c_edit = c_cat = c_mcat = c_rep = c_add = c_kpi = c_amt = c_prn = c_exp = 0
        else:
            c_imp = int(payload.can_import) if payload.can_import is not None else target["can_import"]
            c_edit = int(payload.can_edit_followup) if payload.can_edit_followup is not None else target["can_edit_followup"]
            c_cat = int(payload.can_edit_category) if payload.can_edit_category is not None else int(target["can_edit_category"] or 0)
            c_mcat = int(payload.can_manage_categories) if payload.can_manage_categories is not None else int(target["can_manage_categories"] or 0)
            c_rep = int(payload.can_view_reports) if payload.can_view_reports is not None else int(target["can_view_reports"] or 0)
            c_add = int(payload.can_add_manual_case) if payload.can_add_manual_case is not None else int(target["can_add_manual_case"] or 0)
            c_kpi = int(payload.can_view_dashboard_kpis) if payload.can_view_dashboard_kpis is not None else int(target["can_view_dashboard_kpis"] or 0)
            c_amt = int(payload.can_edit_amounts) if payload.can_edit_amounts is not None else int(target["can_edit_amounts"] or 0)
            c_prn = int(payload.can_print) if payload.can_print is not None else target["can_print"]
            c_exp = int(payload.can_export) if payload.can_export is not None else target["can_export"]

        ts = now_str()
        conn.execute(
            """
            UPDATE users
            SET display_name = ?, role = ?, is_active = ?,
                can_import = ?, can_edit_followup = ?, can_edit_category = ?, can_manage_categories = ?,
                can_view_reports = ?, can_add_manual_case = ?, can_view_dashboard_kpis = ?, can_edit_amounts = ?,
                can_print = ?, can_export = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (new_name, new_role, new_active, c_imp, c_edit, c_cat, c_mcat, c_rep, c_add, c_kpi, c_amt, c_prn, c_exp, ts, target_id),
        )
        if not new_active:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (target_id,))

        log_audit(
            conn,
            action="تعديل مستخدم",
            category="users",
            username=user["username"],
            display_name=user["display_name"],
            details=(
                f"تعديل {target['username']} ({new_name}) | الدور: {ROLE_LABELS[new_role]} | "
                f"الحالة: {'نشط' if new_active else 'موقوف'} | "
                f"الصلاحيات: استيراد={c_imp}, تعديل={c_edit}, تصنيف={c_cat}, إدارة_تصنيفات={c_mcat}, "
                f"تقارير={c_rep}, إضافة_يدوية={c_add}, مؤشرات={c_kpi}, تعديل_مبالغ={c_amt}, طباعة={c_prn}, تصدير={c_exp}"
            ),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (target_id,)).fetchone()
        return {"ok": True, "user": serialize_user(updated)}
    finally:
        conn.close()


@app.post("/api/users/{target_id}/reset-password")
def admin_reset_password(target_id: int, payload: ResetPasswordRequest, user: dict = Depends(require_admin)):
    conn = get_db()
    try:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (target_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="المستخدم غير موجود")

        ts = now_str()
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 1, updated_at = ? WHERE id = ?",
            (hash_password(payload.new_password), ts, target_id),
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (target_id,))
        log_audit(
            conn,
            action="إعادة تعيين كلمة مرور",
            category="users",
            username=user["username"],
            display_name=user["display_name"],
            details=f"تم إعادة تعيين كلمة المرور للمستخدم {target['username']} وإنهاء جلساته",
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
