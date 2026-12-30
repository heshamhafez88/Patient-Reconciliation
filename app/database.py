import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import (
    BACKUPS_DIR,
    DB_PATH,
    DEFAULT_ADMIN_DISPLAY_NAME,
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
)


def get_db(db_path: Optional[Path] = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else DB_PATH
    conn = sqlite3.connect(str(target), check_same_thread=False, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Optional[Path] = None) -> None:
    from .security import hash_password, now_str

    conn = get_db(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('admin', 'collector', 'readonly')),
                is_active INTEGER NOT NULL DEFAULT 1,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                can_import INTEGER NOT NULL DEFAULT 0,
                can_edit_followup INTEGER NOT NULL DEFAULT 0,
                can_edit_category INTEGER NOT NULL DEFAULT 0,
                can_manage_categories INTEGER NOT NULL DEFAULT 0,
                can_view_reports INTEGER NOT NULL DEFAULT 0,
                can_add_manual_case INTEGER NOT NULL DEFAULT 0,
                can_view_dashboard_kpis INTEGER NOT NULL DEFAULT 0,
                can_edit_amounts INTEGER NOT NULL DEFAULT 0,
                can_print INTEGER NOT NULL DEFAULT 0,
                can_export INTEGER NOT NULL DEFAULT 0,
                last_login TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                user_agent TEXT DEFAULT '',
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mrn TEXT,
                eps TEXT,
                patient_name TEXT NOT NULL DEFAULT '',
                adm_date TEXT,
                disch_date TEXT,
                raw_adm_date TEXT DEFAULT '',
                raw_disch_date TEXT DEFAULT '',
                date_fixed INTEGER NOT NULL DEFAULT 0,
                date_fix_note TEXT DEFAULT '',
                los_days INTEGER,
                disch_year INTEGER,
                disch_month INTEGER,
                bal_to_be_paid REAL NOT NULL DEFAULT 0,
                raw_amount TEXT DEFAULT '',
                category TEXT NOT NULL DEFAULT 'تعهدات',
                raw_data TEXT DEFAULT '{}',
                missing_fields TEXT DEFAULT '',
                has_missing_data INTEGER NOT NULL DEFAULT 0,
                is_total_row INTEGER NOT NULL DEFAULT 0,

                -- Follow-up fields
                followup_status TEXT NOT NULL DEFAULT 'قيد المتابعة',
                collected_amount REAL NOT NULL DEFAULT 0,
                remaining_amount REAL NOT NULL DEFAULT 0,
                discount REAL NOT NULL DEFAULT 0.0,
                discount_attachment_path TEXT,
                discount_attachment_name TEXT,
                discount_attachment_uploaded_at TEXT,
                discount_attachment_uploaded_by TEXT,
                last_contact_date TEXT DEFAULT '',
                next_followup_date TEXT DEFAULT '',
                assigned_to TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                special_case TEXT NOT NULL DEFAULT 'normal',

                -- Soft delete & metadata
                is_deleted INTEGER NOT NULL DEFAULT 0,
                deleted_at TEXT,
                deleted_by TEXT,
                source_file TEXT DEFAULT '',
                import_batch_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                updated_by TEXT DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_cases_mrn ON cases(mrn);
            CREATE INDEX IF NOT EXISTS idx_cases_disch_ym ON cases(disch_year, disch_month);
            CREATE INDEX IF NOT EXISTS idx_cases_status ON cases(followup_status);
            CREATE INDEX IF NOT EXISTS idx_cases_category ON cases(category);
            CREATE INDEX IF NOT EXISTS idx_cases_deleted ON cases(is_deleted);

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id INTEGER,
                mrn TEXT DEFAULT '',
                eps TEXT DEFAULT '',
                action TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'followup',
                username TEXT NOT NULL,
                display_name TEXT DEFAULT '',
                details TEXT NOT NULL DEFAULT '',
                amount_delta REAL,
                old_value TEXT DEFAULT '',
                new_value TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_audit_case ON audit_logs(case_id);
            CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at DESC);

            CREATE TABLE IF NOT EXISTS import_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                username TEXT NOT NULL,
                total_rows INTEGER NOT NULL DEFAULT 0,
                added_count INTEGER NOT NULL DEFAULT 0,
                updated_count INTEGER NOT NULL DEFAULT 0,
                skipped_count INTEGER NOT NULL DEFAULT 0,
                ignored_count INTEGER NOT NULL DEFAULT 0,
                dates_fixed_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS import_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                uploaded_by TEXT NOT NULL,
                uploaded_at TEXT NOT NULL,
                added_count INTEGER NOT NULL DEFAULT 0,
                updated_count INTEGER NOT NULL DEFAULT 0,
                backup_path TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS case_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id INTEGER NOT NULL,
                file_path TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_type TEXT NOT NULL DEFAULT 'image',
                source TEXT NOT NULL DEFAULT 'upload',
                uploaded_by TEXT DEFAULT '',
                uploaded_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_case_attachments_case ON case_attachments(case_id);

            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                bg_color TEXT NOT NULL DEFAULT '#ffffff',
                border_color TEXT NOT NULL DEFAULT '',
                is_default INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT ''
            );
            """
        )

        # Safe idempotent migration for existing databases (never drops or clears data)
        existing_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(cases)").fetchall()
        }
        if "notes" not in existing_cols:
            conn.execute("ALTER TABLE cases ADD COLUMN notes TEXT DEFAULT ''")
        if "phone" not in existing_cols:
            conn.execute("ALTER TABLE cases ADD COLUMN phone TEXT DEFAULT ''")
        if "special_case" not in existing_cols:
            conn.execute(
                "ALTER TABLE cases ADD COLUMN special_case TEXT NOT NULL DEFAULT 'normal'"
            )
        if "raw_amount" not in existing_cols:
            conn.execute("ALTER TABLE cases ADD COLUMN raw_amount TEXT DEFAULT ''")
        if "raw_data" not in existing_cols:
            conn.execute("ALTER TABLE cases ADD COLUMN raw_data TEXT DEFAULT '{}'")
        if "missing_fields" not in existing_cols:
            conn.execute("ALTER TABLE cases ADD COLUMN missing_fields TEXT DEFAULT ''")
        if "has_missing_data" not in existing_cols:
            conn.execute(
                "ALTER TABLE cases ADD COLUMN has_missing_data INTEGER NOT NULL DEFAULT 0"
            )
        if "is_total_row" not in existing_cols:
            conn.execute(
                "ALTER TABLE cases ADD COLUMN is_total_row INTEGER NOT NULL DEFAULT 0"
            )
        if "import_batch_id" not in existing_cols:
            conn.execute(
                "ALTER TABLE cases ADD COLUMN import_batch_id INTEGER"
            )
        if "discount" not in existing_cols:
            conn.execute(
                "ALTER TABLE cases ADD COLUMN discount REAL NOT NULL DEFAULT 0.0"
            )
        for att_col in (
            "discount_attachment_path",
            "discount_attachment_name",
            "discount_attachment_uploaded_at",
            "discount_attachment_uploaded_by",
        ):
            if att_col not in existing_cols:
                conn.execute(f"ALTER TABLE cases ADD COLUMN {att_col} TEXT")

        # Auto-migrate any existing single discount attachment into case_attachments (idempotent, never deletes files)
        legacy_atts = conn.execute(
            """
            SELECT id, discount_attachment_path, discount_attachment_name,
                   discount_attachment_uploaded_at, discount_attachment_uploaded_by
            FROM cases
            WHERE discount_attachment_path IS NOT NULL AND TRIM(discount_attachment_path) != ''
            """
        ).fetchall()
        for la in legacy_atts:
            exists_att = conn.execute(
                "SELECT id FROM case_attachments WHERE case_id = ? AND file_path = ?",
                (la["id"], la["discount_attachment_path"]),
            ).fetchone()
            if not exists_att:
                f_name = la["discount_attachment_name"] or la["discount_attachment_path"]
                f_type = "pdf" if str(f_name).lower().endswith(".pdf") or str(la["discount_attachment_path"]).lower().endswith(".pdf") else "image"
                f_src = "scanner" if str(f_name).startswith("ورقة_خصم_") else "upload"
                conn.execute(
                    """
                    INSERT INTO case_attachments (case_id, file_path, file_name, file_type, source, uploaded_by, uploaded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        la["id"],
                        la["discount_attachment_path"],
                        f_name,
                        f_type,
                        f_src,
                        la["discount_attachment_uploaded_by"] or "",
                        la["discount_attachment_uploaded_at"] or now_str(),
                    ),
                )

        # If legacy table still has NOT NULL on mrn/eps or strict UNIQUE(mrn, eps), rebuild safely
        tbl_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='cases'"
        ).fetchone()
        tbl_sql = (tbl_sql_row[0] or "") if tbl_sql_row else ""
        if "UNIQUE(mrn, eps)" in tbl_sql or "mrn TEXT NOT NULL" in tbl_sql:
            conn.execute("ALTER TABLE cases RENAME TO cases_old_mig")
            conn.executescript(
                """
                CREATE TABLE cases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mrn TEXT,
                    eps TEXT,
                    patient_name TEXT NOT NULL DEFAULT '',
                    adm_date TEXT,
                    disch_date TEXT,
                    raw_adm_date TEXT DEFAULT '',
                    raw_disch_date TEXT DEFAULT '',
                    date_fixed INTEGER NOT NULL DEFAULT 0,
                    date_fix_note TEXT DEFAULT '',
                    los_days INTEGER,
                    disch_year INTEGER,
                    disch_month INTEGER,
                    bal_to_be_paid REAL NOT NULL DEFAULT 0,
                    raw_amount TEXT DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'تعهدات',
                    raw_data TEXT DEFAULT '{}',
                    missing_fields TEXT DEFAULT '',
                    has_missing_data INTEGER NOT NULL DEFAULT 0,
                    is_total_row INTEGER NOT NULL DEFAULT 0,
                    followup_status TEXT NOT NULL DEFAULT 'قيد المتابعة',
                    collected_amount REAL NOT NULL DEFAULT 0,
                    remaining_amount REAL NOT NULL DEFAULT 0,
                    last_contact_date TEXT DEFAULT '',
                    next_followup_date TEXT DEFAULT '',
                    assigned_to TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    special_case TEXT NOT NULL DEFAULT 'normal',
                    is_deleted INTEGER NOT NULL DEFAULT 0,
                    deleted_at TEXT,
                    deleted_by TEXT,
                    source_file TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT DEFAULT ''
                );
                """
            )
            old_cols = [
                r[1] for r in conn.execute("PRAGMA table_info(cases_old_mig)").fetchall()
            ]
            new_cols = {
                r[1] for r in conn.execute("PRAGMA table_info(cases)").fetchall()
            }
            shared = [c for c in old_cols if c in new_cols]
            cols_csv = ", ".join(shared)
            conn.execute(f"INSERT INTO cases ({cols_csv}) SELECT {cols_csv} FROM cases_old_mig")
            conn.execute("DROP TABLE cases_old_mig")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_mrn ON cases(mrn)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_disch_ym ON cases(disch_year, disch_month)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_status ON cases(followup_status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_category ON cases(category)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_deleted ON cases(is_deleted)")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cases_special_case ON cases(special_case)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cases_missing_data ON cases(has_missing_data)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cases_import_batch ON cases(import_batch_id)"
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_cases_mrn_eps_unique
            ON cases(mrn, eps)
            WHERE mrn IS NOT NULL AND mrn != '' AND eps IS NOT NULL AND eps != '' AND is_total_row = 0
            """
        )

        # Safe migration for users.can_edit_category & can_manage_categories
        user_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()
        }
        if "can_edit_category" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN can_edit_category INTEGER NOT NULL DEFAULT 0"
            )
            conn.execute(
                "UPDATE users SET can_edit_category = 1 WHERE role = 'admin'"
            )
        if "can_manage_categories" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN can_manage_categories INTEGER NOT NULL DEFAULT 0"
            )
            conn.execute(
                "UPDATE users SET can_manage_categories = 1 WHERE role = 'admin'"
            )
        for new_perm_col in ("can_view_reports", "can_add_manual_case", "can_view_dashboard_kpis", "can_edit_amounts"):
            if new_perm_col not in user_cols:
                conn.execute(
                    f"ALTER TABLE users ADD COLUMN {new_perm_col} INTEGER NOT NULL DEFAULT 0"
                )
                conn.execute(
                    f"UPDATE users SET {new_perm_col} = 1 WHERE role = 'admin'"
                )

        # Seed default categories idempotently
        ts_cat = now_str()
        default_cats = [
            ("تعهدات", "#ffffff", "", 1),
            ("وفاة", "#fde8e8", "#991b1b", 1),
            ("الهلال الأحمر", "#ffedd5", "#c2410c", 1),
            ("مضاعفات", "#fef9c3", "#a16207", 1),
            ("شكوى", "#f3e8ff", "#7e22ce", 1),
        ]
        for c_name, c_bg, c_border, c_def in default_cats:
            conn.execute(
                """
                INSERT OR IGNORE INTO categories (name, bg_color, border_color, is_default, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (c_name, c_bg, c_border, c_def, ts_cat),
            )
        # Ensure any custom category already in cases exists in categories table
        for r in conn.execute(
            "SELECT DISTINCT TRIM(category) FROM cases WHERE category IS NOT NULL AND TRIM(category) != ''"
        ).fetchall():
            conn.execute(
                """
                INSERT OR IGNORE INTO categories (name, bg_color, border_color, is_default, created_at)
                VALUES (?, '#f8fafc', '#64748b', 0, ?)
                """,
                (r[0], ts_cat),
            )

        # Ensure default admin HISHAM exists
        existing_admin = conn.execute(
            "SELECT id FROM users WHERE username = ?",
            (DEFAULT_ADMIN_USERNAME,),
        ).fetchone()
        if not existing_admin:
            ts = now_str()
            conn.execute(
                """
                INSERT INTO users (
                    username, display_name, password_hash, role,
                    is_active, must_change_password,
                    can_import, can_edit_followup, can_edit_category, can_manage_categories,
                    can_view_reports, can_add_manual_case, can_view_dashboard_kpis, can_edit_amounts,
                    can_print, can_export,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 'admin', 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, ?, ?)
                """,
                (
                    DEFAULT_ADMIN_USERNAME,
                    DEFAULT_ADMIN_DISPLAY_NAME,
                    hash_password(DEFAULT_ADMIN_PASSWORD),
                    ts,
                    ts,
                ),
            )
            conn.execute(
                """
                INSERT INTO audit_logs (action, category, username, display_name, details, created_at)
                VALUES (?, 'system', 'SYSTEM', 'النظام', ?, ?)
                """,
                (
                    "تهيئة النظام",
                    f"تم إنشاء حساب المدير الافتراضي ({DEFAULT_ADMIN_USERNAME} - {DEFAULT_ADMIN_DISPLAY_NAME}) تلقائياً.",
                    ts,
                ),
            )
        conn.commit()
    finally:
        conn.close()


def log_audit(
    conn: sqlite3.Connection,
    *,
    action: str,
    username: str,
    display_name: str = "",
    details: str = "",
    category: str = "followup",
    case_id: Optional[int] = None,
    mrn: str = "",
    eps: str = "",
    amount_delta: Optional[float] = None,
    old_value: str = "",
    new_value: str = "",
) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        """
        INSERT INTO audit_logs (
            case_id, mrn, eps, action, category, username, display_name,
            details, amount_delta, old_value, new_value, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            case_id,
            str(mrn or ""),
            str(eps or ""),
            action,
            category,
            username,
            display_name,
            details,
            amount_delta,
            old_value,
            new_value,
            ts,
        ),
    )


def create_backup(prefix: str = "backup") -> Path:
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = BACKUPS_DIR / f"{prefix}_{ts}.db"
    # Use SQLite online backup API for WAL safety
    src = get_db()
    try:
        dst = sqlite3.connect(str(backup_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return backup_path


def restore_backup_file(uploaded_path: Path) -> Path:
    # Validate SQLite integrity before replacing
    check_conn = sqlite3.connect(str(uploaded_path))
    try:
        res = check_conn.execute("PRAGMA integrity_check").fetchone()
        if not res or str(res[0]).lower() != "ok":
            raise ValueError("ملف قاعدة البيانات تالف أو غير صالح")
        tables = {
            r[0]
            for r in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "cases" not in tables or "users" not in tables:
            raise ValueError("الملف المرفوع لا يحتوي على جداول نظام متابعة مرضى التعهدات")
    finally:
        check_conn.close()

    # Safety backup before overwriting
    safety_backup = create_backup(prefix="pre_restore")

    # Replace via SQLite backup API to avoid locked-file errors on Windows
    src = sqlite3.connect(str(uploaded_path))
    try:
        dst = get_db()
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()

    # Re-run init_db to ensure schema compatibility
    init_db()
    return safety_backup


def reset_patient_data(username: str, display_name: str = "", make_backup: bool = True) -> dict:
    """Safely clears cases, audit_logs, and import_batches while keeping users & settings intact."""
    safety_name = ""
    if make_backup:
        safety = create_backup(prefix="pre_reset")
        safety_name = safety.name
    conn = get_db()
    try:
        cases_cnt = conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        audit_cnt = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
        imp_cnt = conn.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0]

        conn.execute("DELETE FROM cases")
        conn.execute("DELETE FROM audit_logs")
        conn.execute("DELETE FROM import_batches")
        conn.execute(
            "DELETE FROM sqlite_sequence WHERE name IN ('cases', 'audit_logs', 'import_batches')"
        )
        backup_note = f" | نسخة الأمان: {safety_name}" if safety_name else " | بدون نسخة احتياطية"
        log_audit(
            conn,
            action="حذف جميع البيانات",
            category="system",
            username=username,
            display_name=display_name,
            details=(
                f"تم حذف جميع بيانات المرضى وسجل الحركات والاستيراد فقط مع الإبقاء على المستخدمين والصلاحيات "
                f"(حالات: {cases_cnt} | حركات: {audit_cnt} | استيراد: {imp_cnt}{backup_note})"
            ),
        )
        conn.commit()
        return {
            "deleted_cases": cases_cnt,
            "deleted_audit_logs": audit_cnt,
            "deleted_import_batches": imp_cnt,
            "safety_backup": safety_name,
        }
    finally:
        conn.close()
