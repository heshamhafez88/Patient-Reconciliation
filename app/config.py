from pathlib import Path
import sys

# Support both normal script run and frozen (PyInstaller) run
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent

DATA_DIR = BASE_DIR / "data"
BACKUPS_DIR = DATA_DIR / "backups"
UPLOADS_DIR = BASE_DIR / "uploads"
DISCOUNT_SCANS_DIR = UPLOADS_DIR / "discount_scans"
STATIC_DIR = BASE_DIR / "static"
DB_PATH = DATA_DIR / "patients.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)
BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
DISCOUNT_SCANS_DIR.mkdir(parents=True, exist_ok=True)

APP_NAME = "نظام متابعة مرضى التعهدات"
SERVER_PORT = 8050
DEFAULT_ADMIN_USERNAME = "HISHAM"
DEFAULT_ADMIN_DISPLAY_NAME = "هشام مجدي"
DEFAULT_ADMIN_PASSWORD = "Hisham@2026"

FOLLOWUP_STATUSES = [
    "قيد المتابعة",
    "تحتاج مراجعة تاريخ",
    "تم مراجعة الرصيد",
    "تم التواصل",
    "وعد بالسداد",
    "تم السداد جزئياً",
    "تم السداد بالكامل",
    "تعثر",
    "تحويل للشؤون القانونية",
]

ARABIC_MONTHS = {
    1: "يناير",
    2: "فبراير",
    3: "مارس",
    4: "أبريل",
    5: "مايو",
    6: "يونيو",
    7: "يوليو",
    8: "أغسطس",
    9: "سبتمبر",
    10: "أكتوبر",
    11: "نوفمبر",
    12: "ديسمبر",
}

ROLE_LABELS = {
    "admin": "مدير النظام",
    "collector": "موظف متابعة / تحصيل",
    "readonly": "عرض فقط",
}

CATEGORY_OPTIONS = [
    "تعهدات",
    "وفاة",
    "الهلال الأحمر",
    "مضاعفات",
    "شكوى",
]


