import csv
import io
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, List, Optional, Tuple

import openpyxl
from hijridate import Hijri

from .database import create_backup, log_audit


HEADER_ALIASES = {
    "mrn": "mrn",
    "رقم الملف": "mrn",
    "eps": "eps",
    "الحلقة": "eps",
    "patient name": "patient_name",
    "patient_name": "patient_name",
    "اسم المريض": "patient_name",
    "adm date": "adm_date",
    "adm_date": "adm_date",
    "admission date": "adm_date",
    "تاريخ الدخول": "adm_date",
    "disch date": "disch_date",
    "disch_date": "disch_date",
    "discharge date": "disch_date",
    "تاريخ الخروج": "disch_date",
    "bal.to be paid": "bal_to_be_paid",
    "bal. to be paid": "bal_to_be_paid",
    "bal to be paid": "bal_to_be_paid",
    "balance": "bal_to_be_paid",
    "remaining": "bal_to_be_paid",
    "الرصيد": "bal_to_be_paid",
    "المتبقي": "bal_to_be_paid",
    "الرصيد المتبقي": "bal_to_be_paid",
    "المبلغ المستحق": "bal_to_be_paid",
    "التصنيف": "category",
    "category": "category",
    "phone": "phone",
    "mobile": "phone",
    "tel": "phone",
    "رقم الجوال": "phone",
    "الجوال": "phone",
    "رقم الهاتف": "phone",
    "الملاحظات": "notes",
    "ملاحظات": "notes",
    "ملاحظة": "notes",
    "notes": "notes",
    "note": "notes",
    "remarks": "notes",
}

TOTAL_KEYWORDS = ("total", "grand total", "المجموع", "الإجمالي", "الاجمالي", "اجمالي", "إجمالي")

ARABIC_DIGITS_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _norm_header(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


def _norm_id(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        s = str(val).strip()
        return s or None
    s = str(val).strip().translate(ARABIC_DIGITS_MAP)
    if not s:
        return None
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def _norm_phone(val: Any) -> str:
    """Normalize phone number as TEXT, preserving leading zeros and stripping trailing .0 floats."""
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return str(val).strip()
    if isinstance(val, int):
        return str(val)
    s = str(val).strip()
    if not s:
        return ""
    s_ascii = s.translate(ARABIC_DIGITS_MAP)
    if s_ascii.endswith(".0") and s_ascii[:-2].isdigit():
        return s_ascii[:-2]
    return s


def _parse_amount_safe(val: Any) -> Tuple[float, str, bool]:
    """Returns (numeric_amount, raw_amount_str, is_missing_or_invalid)."""
    if val is None:
        return 0.0, "", True
    if isinstance(val, (int, float)):
        return round(float(val), 2), str(val), False
    raw = str(val).strip()
    if not raw:
        return 0.0, "", True
    cleaned = raw.translate(ARABIC_DIGITS_MAP).replace(",", "").replace(" ", "")
    try:
        return round(float(cleaned), 2), raw, False
    except ValueError:
        return 0.0, raw, True


def _try_hijri_to_gregorian(y: int, m: int, d: int) -> Optional[date]:
    try:
        g = Hijri(y, m, d).to_gregorian()
        return date(g.year, g.month, g.day)
    except (ValueError, OverflowError):
        return None


def _try_gregorian(y: int, m: int, d: int) -> Optional[date]:
    if not (1990 <= y <= 2100):
        return None
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _is_hijri_year(y: int) -> bool:
    return 1350 <= y <= 1500


def _is_greg_year(y: int) -> bool:
    return 1990 <= y <= 2100


def _try_excel_serial(val: Any) -> Optional[Tuple[date, str]]:
    """Convert Excel serial date number (int, float, or numeric string in 20000..60000) to Gregorian date."""
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        raw = str(int(num)) if num.is_integer() else str(val)
    else:
        s = str(val).strip().translate(ARABIC_DIGITS_MAP).replace(",", "")
        if not re.match(r"^\d+(\.\d+)?$", s):
            return None
        num = float(s)
        raw = s
    if not (20000 <= num <= 60000):
        return None
    try:
        dt = datetime(1899, 12, 30) + timedelta(days=int(num))
        return dt.date(), raw
    except (ValueError, OverflowError):
        return None


def _date_candidates(val: Any) -> Tuple[List[Tuple[date, bool, bool]], str, bool]:
    """
    Returns (candidates, raw_str, parse_failed).
    Each candidate is (gregorian_date_obj, was_swapped, was_hijri).
    - Excel serial date numbers (20000..60000) are converted via 1899-12-30 + days.
    - Years in 1350..1500 are treated as Hijri (Umm al-Qura) and converted to Gregorian.
    - Years in 1990..2100 are treated as Gregorian with reversed-Excel-date auto-correction.
    """
    if val is None:
        return [], "", False

    # Case 0a: Excel serial date number (int, float, or numeric string like "45472")
    serial_res = _try_excel_serial(val)
    if serial_res is not None:
        d_serial, raw_serial = serial_res
        return [(d_serial, False, False)], raw_serial, False

    if isinstance(val, (datetime, date)):
        d = val.date() if isinstance(val, datetime) else val
        raw = d.strftime("%Y-%m-%d")
        cands: List[Tuple[date, bool, bool]] = []
        if _is_hijri_year(d.year):
            if d.day != d.month and d.day <= 12 and d.month <= 12:
                g_sw = _try_hijri_to_gregorian(d.year, d.day, d.month)
                if g_sw:
                    cands.append((g_sw, True, True))
            g_raw = _try_hijri_to_gregorian(d.year, d.month, d.day)
            if g_raw:
                cands.append((g_raw, False, True))
            return cands, raw, len(cands) == 0
        if _is_greg_year(d.year):
            if d.day != d.month and d.day <= 12 and d.month <= 12:
                sw = _try_gregorian(d.year, d.day, d.month)
                if sw:
                    cands.append((sw, True, False))
            cands.append((d, False, False))
            return cands, raw, False
        return [], raw, True

    s = str(val).strip().translate(ARABIC_DIGITS_MAP)
    if not s:
        return [], "", False

    s_date = s.split(" ")[0].split("T")[0].strip()
    s_date = re.sub(r"[هـhH]+$", "", s_date).strip()

    m_iso = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", s_date)
    if m_iso:
        y, mo, da = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        cands = []
        if _is_hijri_year(y):
            g_raw = _try_hijri_to_gregorian(y, mo, da)
            if g_raw:
                cands.append((g_raw, False, True))
            if da != mo and da <= 12 and mo <= 12:
                g_sw = _try_hijri_to_gregorian(y, da, mo)
                if g_sw:
                    cands.append((g_sw, True, True))
            elif not g_raw and mo > 12 and da <= 12:
                g_sw = _try_hijri_to_gregorian(y, da, mo)
                if g_sw:
                    cands.append((g_sw, True, True))
            return cands, s, len(cands) == 0

        if _is_greg_year(y):
            if da != mo and da <= 12 and mo <= 12:
                g_sw = _try_gregorian(y, da, mo)
                if g_sw:
                    cands.append((g_sw, True, False))
            g_raw = _try_gregorian(y, mo, da)
            if g_raw:
                cands.append((g_raw, False, False))
            elif mo > 12 and da <= 12:
                g_sw = _try_gregorian(y, da, mo)
                if g_sw:
                    cands.append((g_sw, True, False))
            return cands, s, len(cands) == 0

        return [], s, True

    m_dmy = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", s_date)
    if m_dmy:
        da, mo, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if y < 100:
            y += 2000 if y < 70 else 1900

        if _is_hijri_year(y):
            cands = []
            g_raw = _try_hijri_to_gregorian(y, mo, da)
            if g_raw:
                cands.append((g_raw, False, True))
            elif mo > 12 and da <= 12:
                g_sw = _try_hijri_to_gregorian(y, da, mo)
                if g_sw:
                    cands.append((g_sw, True, True))
            return cands, s, len(cands) == 0

        if _is_greg_year(y):
            cands = []
            g_raw = _try_gregorian(y, mo, da)
            if g_raw:
                cands.append((g_raw, False, False))
            elif mo > 12 and da <= 12:
                g_sw = _try_gregorian(y, da, mo)
                if g_sw:
                    cands.append((g_sw, True, False))
            return cands, s, len(cands) == 0

        return [], s, True

    return [], s, True


def resolve_date_pair(raw_adm: Any, raw_disch: Any) -> dict:
    adm_cands, adm_str, adm_failed = _date_candidates(raw_adm)
    disch_cands, disch_str, disch_failed = _date_candidates(raw_disch)

    if not adm_cands and not disch_cands:
        return {
            "adm_date": None,
            "disch_date": None,
            "raw_adm_date": adm_str,
            "raw_disch_date": disch_str,
            "los_days": None,
            "date_fixed": 0,
            "date_fix_note": "",
            "hijri_count": 0,
            "parse_failed": bool(adm_failed or disch_failed),
            "disch_year": None,
            "disch_month": None,
        }

    if not adm_cands:
        d, sw, hj = disch_cands[0]
        notes = []
        if hj:
            notes.append(f"هجري→ميلادي (الخروج): {disch_str} → {d.isoformat()}")
        elif sw:
            notes.append(f"تم تصحيح تاريخ الخروج ({disch_str} → {d.isoformat()})")
        return {
            "adm_date": None,
            "disch_date": d.isoformat(),
            "raw_adm_date": adm_str,
            "raw_disch_date": disch_str,
            "los_days": None,
            "date_fixed": 1 if (sw or hj) else 0,
            "date_fix_note": " | ".join(notes),
            "hijri_count": 1 if hj else 0,
            "parse_failed": bool(adm_failed),
            "disch_year": d.year,
            "disch_month": d.month,
        }

    if not disch_cands:
        a, sw, hj = adm_cands[0]
        notes = []
        if hj:
            notes.append(f"هجري→ميلادي (الدخول): {adm_str} → {a.isoformat()}")
        elif sw:
            notes.append(f"تم تصحيح تاريخ الدخول ({adm_str} → {a.isoformat()})")
        return {
            "adm_date": a.isoformat(),
            "disch_date": None,
            "raw_adm_date": adm_str,
            "raw_disch_date": disch_str,
            "los_days": None,
            "date_fixed": 1 if (sw or hj) else 0,
            "date_fix_note": " | ".join(notes),
            "hijri_count": 1 if hj else 0,
            "parse_failed": bool(disch_failed),
            "disch_year": None,
            "disch_month": None,
        }

    valid_pairs = []
    for a, a_sw, a_hj in adm_cands:
        for d, d_sw, d_hj in disch_cands:
            diff = (d - a).days
            if diff >= 0:
                valid_pairs.append((diff, 0 if (a_sw or d_sw) else 1, a, a_sw, a_hj, d, d_sw, d_hj))

    if valid_pairs:
        valid_pairs.sort(key=lambda x: (x[0], x[1]))
        los, _, best_a, a_sw, a_hj, best_d, d_sw, d_hj = valid_pairs[0]
    else:
        best_a, a_sw, a_hj = adm_cands[0]
        best_d, d_sw, d_hj = disch_cands[0]
        los = (best_d - best_a).days

    notes = []
    if a_hj:
        notes.append(f"دخول هجري→ميلادي: {adm_str} → {best_a.isoformat()}")
    elif a_sw:
        notes.append(f"تاريخ الدخول: {adm_str} → {best_a.isoformat()}")
    if d_hj:
        notes.append(f"خروج هجري→ميلادي: {disch_str} → {best_d.isoformat()}")
    elif d_sw:
        notes.append(f"تاريخ الخروج: {disch_str} → {best_d.isoformat()}")

    hijri_count = int(bool(a_hj)) + int(bool(d_hj))

    return {
        "adm_date": best_a.isoformat(),
        "disch_date": best_d.isoformat(),
        "raw_adm_date": adm_str,
        "raw_disch_date": disch_str,
        "los_days": los,
        "date_fixed": 1 if (a_sw or d_sw or a_hj or d_hj) else 0,
        "date_fix_note": " | ".join(notes),
        "hijri_count": hijri_count,
        "parse_failed": False,
        "disch_year": best_d.year,
        "disch_month": best_d.month,
    }


def _read_rows_from_bytes(content: bytes, filename: str) -> List[List[Any]]:
    ext = Path(filename).suffix.lower()
    if ext == ".csv":
        text = None
        for enc in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("تعذر قراءة ترميز ملف CSV")
        reader = csv.reader(io.StringIO(text))
        return [list(r) for r in reader]

    if ext == ".xls":
        import xlrd

        wb = xlrd.open_workbook(file_contents=content)
        ws = wb.sheet_by_index(0)
        rows = []
        for r_idx in range(ws.nrows):
            row = []
            for c_idx in range(ws.ncols):
                cell = ws.cell(r_idx, c_idx)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    dt = xlrd.xldate_as_datetime(cell.value, wb.datemode)
                    row.append(dt)
                else:
                    row.append(cell.value)
            rows.append(row)
        return rows

    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    ws = wb.active
    rows = []
    for row in ws.iter_rows(values_only=True):
        rows.append(list(row))
    return rows


def _detect_header_row(rows: List[List[Any]]) -> Tuple[int, dict, dict]:
    """Returns (header_idx, mapped_cols, extra_cols_map {col_idx: header_name})."""
    for idx, row in enumerate(rows[:15]):
        mapping = {}
        extra_cols = {}
        for col_idx, cell in enumerate(row):
            norm = _norm_header(cell)
            if norm in HEADER_ALIASES and HEADER_ALIASES[norm] not in mapping:
                mapping[HEADER_ALIASES[norm]] = col_idx
            elif cell is not None and str(cell).strip() != "":
                extra_cols[col_idx] = str(cell).strip()
        if "mrn" in mapping or "patient_name" in mapping or len(mapping) >= 2:
            return idx, mapping, extra_cols
    raise ValueError(
        "لم يتم العثور على صف العناوين في الملف (مثل: MRN, EPS, Patient name, Adm Date, Disch Date, Bal.to be paid, التصنيف)"
    )


def _is_total_summary_row(mrn: Optional[str], eps: Optional[str], patient_name: str, has_amount: bool) -> bool:
    mrn_low = (mrn or "").strip().lower()
    name_low = (patient_name or "").strip().lower()
    if mrn_low in TOTAL_KEYWORDS or name_low in TOTAL_KEYWORDS:
        return True
    # Classic Excel bottom total row: empty MRN, empty EPS, empty name, only amount filled
    if not mrn and not eps and not patient_name and has_amount:
        return True
    return False


def _serialize_extra_val(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return str(v).strip()


def import_file_to_db(
    conn: sqlite3.Connection,
    content: bytes,
    filename: str,
    username: str,
    display_name: str = "",
) -> dict:
    rows = _read_rows_from_bytes(content, filename)
    if not rows:
        raise ValueError("الملف المرفوع فارغ")

    header_idx, col_map, extra_cols = _detect_header_row(rows)

    def get_col(row: List[Any], key: str) -> Any:
        c = col_map.get(key)
        if c is None or c >= len(row):
            return None
        return row[c]

    added = 0
    updated = 0
    skipped = 0
    empty_skipped = 0
    dates_fixed = 0
    hijri_converted = 0
    source_non_empty_rows = 0
    missing_data_count = 0
    missing_mrn_count = 0
    missing_date_count = 0
    missing_amount_count = 0
    phone_imported_count = 0
    notes_imported_count = 0
    phone_updated_count = 0
    notes_updated_count = 0
    phone_col_mapped = "phone" in col_map
    notes_col_mapped = "notes" in col_map
    total_rows_detected = []
    fixed_samples = []
    unparsed_dates = []
    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Take an automatic safety backup before modifying DB with a new import
    pre_backup = create_backup(prefix="pre_import")
    batch_cur = conn.execute(
        """
        INSERT INTO import_logs (filename, uploaded_by, uploaded_at, added_count, updated_count, backup_path)
        VALUES (?, ?, ?, 0, 0, ?)
        """,
        (filename, username, now_ts, str(pre_backup)),
    )
    import_batch_id = batch_cur.lastrowid

    for excel_row_offset, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        # Skip ONLY rows that are 100% completely empty
        if not row or all(c is None or str(c).strip() == "" for c in row):
            empty_skipped += 1
            continue

        source_non_empty_rows += 1

        mrn = _norm_id(get_col(row, "mrn"))
        eps = _norm_id(get_col(row, "eps"))
        patient_name = str(get_col(row, "patient_name") or "").strip()
        bal, raw_amount, amount_missing = _parse_amount_safe(get_col(row, "bal_to_be_paid"))
        category = str(get_col(row, "category") or "تعهدات").strip() or "تعهدات"
        phone_from_file = _norm_phone(get_col(row, "phone"))
        raw_notes_val = get_col(row, "notes")
        notes_from_file = "" if raw_notes_val is None else str(raw_notes_val).strip()
        if phone_from_file:
            phone_imported_count += 1
        if notes_from_file:
            notes_imported_count += 1

        # Preserve any extra columns from Excel in raw_data JSON
        raw_extra = {}
        for col_idx, col_name in extra_cols.items():
            if col_idx < len(row):
                raw_extra[col_name] = _serialize_extra_val(row[col_idx])
        raw_data_json = json.dumps(raw_extra, ensure_ascii=False)

        is_total_row = _is_total_summary_row(mrn, eps, patient_name, has_amount=(not amount_missing or bal != 0))
        d_info = resolve_date_pair(get_col(row, "adm_date"), get_col(row, "disch_date"))

        if d_info["hijri_count"]:
            hijri_converted += d_info["hijri_count"]
        if d_info["date_fixed"]:
            dates_fixed += 1
            if len(fixed_samples) < 10:
                fixed_samples.append(
                    {
                        "mrn": mrn or "",
                        "eps": eps or "",
                        "patient_name": patient_name,
                        "note": d_info["date_fix_note"],
                        "los_days": d_info["los_days"],
                    }
                )

        # Build missing fields list (for non-total rows)
        missing_list = []
        if is_total_row:
            total_rows_detected.append(
                {
                    "row": excel_row_offset,
                    "label": patient_name or mrn or "صف إجمالي",
                    "amount": bal,
                    "raw_amount": raw_amount,
                }
            )
            followup_status = "قيد المتابعة"
            has_missing_data = 0
            missing_fields_str = ""
        else:
            if not mrn:
                missing_list.append("mrn")
                missing_mrn_count += 1
            if not eps:
                missing_list.append("eps")
            if not patient_name:
                missing_list.append("patient_name")
            if not d_info["adm_date"] or not d_info["disch_date"]:
                missing_list.append("date")
                missing_date_count += 1
            if d_info["parse_failed"]:
                missing_list.append("date_review")
                unparsed_dates.append(
                    {
                        "row": excel_row_offset,
                        "mrn": mrn or "",
                        "eps": eps or "",
                        "patient_name": patient_name,
                        "raw_adm": d_info["raw_adm_date"],
                        "raw_disch": d_info["raw_disch_date"],
                    }
                )
            if amount_missing:
                missing_list.append("amount")
                missing_amount_count += 1

            has_missing_data = 1 if missing_list else 0
            if has_missing_data:
                missing_data_count += 1
            missing_fields_str = ",".join(missing_list)
            followup_status = "تحتاج مراجعة تاريخ" if d_info["parse_failed"] else "قيد المتابعة"

        # Merge ONLY when BOTH MRN & EPS are present and row is NOT a total row.
        # Incomplete rows (missing MRN or EPS) are ALWAYS inserted independently with NULL & unique id.
        existing = None
        if mrn and eps and not is_total_row:
            existing = conn.execute(
                "SELECT * FROM cases WHERE mrn = ? AND eps = ? AND is_total_row = 0",
                (mrn, eps),
            ).fetchone()

        if not existing:
            conn.execute(
                """
                INSERT INTO cases (
                    mrn, eps, patient_name,
                    adm_date, disch_date, raw_adm_date, raw_disch_date,
                    date_fixed, date_fix_note, los_days,
                    disch_year, disch_month,
                    bal_to_be_paid, raw_amount, category, raw_data,
                    missing_fields, has_missing_data, is_total_row,
                    followup_status, collected_amount, remaining_amount,
                    notes, phone, is_deleted, source_file, import_batch_id, created_at, updated_at, updated_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 0, ?, ?, ?, ?, ?)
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
                    raw_amount,
                    category,
                    raw_data_json,
                    missing_fields_str,
                    has_missing_data,
                    1 if is_total_row else 0,
                    followup_status,
                    bal,
                    notes_from_file,
                    phone_from_file,
                    filename,
                    import_batch_id,
                    now_ts,
                    now_ts,
                    username,
                ),
            )
            added += 1
        else:
            existing_phone = (existing["phone"] or "").strip()
            existing_notes = (existing["notes"] or "").strip()
            final_phone = phone_from_file if phone_from_file else existing_phone
            final_notes = notes_from_file if notes_from_file else existing_notes
            phone_changed = bool(phone_from_file) and (phone_from_file != existing_phone)
            notes_changed = bool(notes_from_file) and (notes_from_file != existing_notes)

            changed = (
                existing["patient_name"] != patient_name
                or existing["adm_date"] != d_info["adm_date"]
                or existing["disch_date"] != d_info["disch_date"]
                or round(float(existing["bal_to_be_paid"]), 2) != bal
                or existing["category"] != category
                or (existing["raw_data"] or "{}") != raw_data_json
                or existing["is_deleted"] == 1
                or phone_changed
                or notes_changed
            )
            if not changed:
                skipped += 1
                continue

            collected = float(existing["collected_amount"] or 0.0)
            remaining = round(bal - collected, 2)
            conn.execute(
                """
                UPDATE cases
                SET patient_name = ?,
                    adm_date = ?,
                    disch_date = ?,
                    raw_adm_date = ?,
                    raw_disch_date = ?,
                    date_fixed = ?,
                    date_fix_note = ?,
                    los_days = ?,
                    disch_year = ?,
                    disch_month = ?,
                    bal_to_be_paid = ?,
                    raw_amount = ?,
                    remaining_amount = ?,
                    category = ?,
                    raw_data = ?,
                    missing_fields = ?,
                    has_missing_data = ?,
                    phone = ?,
                    notes = ?,
                    is_deleted = 0,
                    deleted_at = NULL,
                    deleted_by = NULL,
                    source_file = ?,
                    updated_at = ?,
                    updated_by = ?
                WHERE id = ?
                """,
                (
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
                    raw_amount,
                    remaining,
                    category,
                    raw_data_json,
                    missing_fields_str,
                    has_missing_data,
                    final_phone,
                    final_notes,
                    filename,
                    now_ts,
                    username,
                    existing["id"],
                ),
            )
            if phone_changed or notes_changed:
                change_parts = []
                if phone_changed:
                    phone_updated_count += 1
                    change_parts.append(f"الجوال: ({existing_phone or 'فارغ'}) ← ({final_phone})")
                if notes_changed:
                    notes_updated_count += 1
                    change_parts.append(f"الملاحظات: ({existing_notes or 'فارغ'}) ← ({final_notes})")
                log_audit(
                    conn,
                    action="ربط/تحديث جوال وملاحظات من Excel",
                    category="import",
                    username=username,
                    display_name=display_name,
                    case_id=existing["id"],
                    mrn=mrn or "",
                    eps=eps or "",
                    details=f"الملف: {filename} | " + " | ".join(change_parts),
                )
            updated += 1

    saved_rows = added + updated + skipped

    conn.execute(
        "UPDATE import_logs SET added_count = ?, updated_count = ? WHERE id = ?",
        (added, updated, import_batch_id),
    )

    conn.execute(
        """
        INSERT INTO import_batches (
            filename, username, total_rows, added_count, updated_count,
            skipped_count, ignored_count, dates_fixed_count, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            filename,
            username,
            source_non_empty_rows,
            added,
            updated,
            skipped,
            empty_skipped,
            dates_fixed,
            now_ts,
        ),
    )

    log_audit(
        conn,
        action="استيراد ملف Excel",
        category="import",
        username=username,
        display_name=display_name,
        details=(
            f"الملف: {filename} | صفوف الملف: {source_non_empty_rows} | محفوظة: {saved_rows} | "
            f"مضاف: {added} | محدّث: {updated} | متخطى: {skipped} | "
            f"بيانات ناقصة: {missing_data_count} | صفوف إجمالي: {len(total_rows_detected)} | "
            f"هجري محوّل: {hijri_converted} | تواريخ معدّلة: {dates_fixed} | "
            f"أرقام جوال مستوردة: {phone_imported_count} (محدّثة: {phone_updated_count}) | "
            f"ملاحظات مستوردة: {notes_imported_count} (محدّثة: {notes_updated_count})"
        ),
    )
    conn.commit()

    return {
        "batch_id": import_batch_id,
        "backup_file": pre_backup.name,
        "filename": filename,
        "total_rows": source_non_empty_rows,
        "source_non_empty_rows": source_non_empty_rows,
        "saved_rows": saved_rows,
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "ignored": empty_skipped,
        "empty_skipped": empty_skipped,
        "dates_fixed": dates_fixed,
        "hijri_converted": hijri_converted,
        "missing_data_count": missing_data_count,
        "missing_mrn_count": missing_mrn_count,
        "missing_date_count": missing_date_count,
        "missing_amount_count": missing_amount_count,
        "phone_imported_count": phone_imported_count,
        "notes_imported_count": notes_imported_count,
        "phone_updated_count": phone_updated_count,
        "notes_updated_count": notes_updated_count,
        "phone_col_mapped": phone_col_mapped,
        "notes_col_mapped": notes_col_mapped,
        "total_rows_detected": total_rows_detected,
        "unparsed_dates": unparsed_dates,
        "fixed_samples": fixed_samples,
    }


def reprocess_existing_dates(conn: sqlite3.Connection, username: str, display_name: str = "") -> dict:
    """Re-parse raw_adm_date / raw_disch_date for all existing non-deleted cases in SQLite."""
    rows = conn.execute("SELECT * FROM cases WHERE is_deleted = 0").fetchall()
    updated_count = 0
    still_failed = 0

    for row in rows:
        raw_adm = row["raw_adm_date"] or row["adm_date"] or ""
        raw_disch = row["raw_disch_date"] or row["disch_date"] or ""
        d_info = resolve_date_pair(raw_adm, raw_disch)

        if d_info["parse_failed"]:
            still_failed += 1

        is_total = int(row["is_total_row"] or 0)
        missing_list = []
        if not is_total:
            if not row["mrn"]:
                missing_list.append("mrn")
            if not row["eps"]:
                missing_list.append("eps")
            if not (row["patient_name"] or "").strip():
                missing_list.append("patient_name")
            if not d_info["adm_date"] or not d_info["disch_date"]:
                missing_list.append("date")
            if d_info["parse_failed"]:
                missing_list.append("date_review")
            raw_amt = (row["raw_amount"] or "").strip()
            if row["raw_amount"] is not None and raw_amt == "" and float(row["bal_to_be_paid"] or 0) == 0:
                missing_list.append("amount")
            elif raw_amt:
                _, _, amt_bad = _parse_amount_safe(raw_amt)
                if amt_bad:
                    missing_list.append("amount")

        new_has_missing = 1 if missing_list else 0
        new_missing_str = ",".join(missing_list)
        new_status = row["followup_status"]
        if not d_info["parse_failed"] and new_status == "تحتاج مراجعة تاريخ":
            new_status = "قيد المتابعة"
        elif d_info["parse_failed"] and not is_total:
            new_status = "تحتاج مراجعة تاريخ"

        changed = (
            row["adm_date"] != d_info["adm_date"]
            or row["disch_date"] != d_info["disch_date"]
            or row["disch_year"] != d_info["disch_year"]
            or row["disch_month"] != d_info["disch_month"]
            or row["followup_status"] != new_status
            or int(row["has_missing_data"] or 0) != new_has_missing
        )
        if changed:
            conn.execute(
                """
                UPDATE cases
                SET adm_date = ?,
                    disch_date = ?,
                    los_days = ?,
                    disch_year = ?,
                    disch_month = ?,
                    date_fixed = ?,
                    date_fix_note = ?,
                    followup_status = ?,
                    missing_fields = ?,
                    has_missing_data = ?
                WHERE id = ?
                """,
                (
                    d_info["adm_date"],
                    d_info["disch_date"],
                    d_info["los_days"],
                    d_info["disch_year"],
                    d_info["disch_month"],
                    d_info["date_fixed"],
                    d_info["date_fix_note"],
                    new_status,
                    new_missing_str,
                    new_has_missing,
                    row["id"],
                ),
            )
            updated_count += 1

    log_audit(
        conn,
        action="إعادة معالجة التواريخ",
        category="system",
        username=username,
        display_name=display_name,
        details=f"تمت إعادة معالجة {len(rows)} سجل | تم تحديث: {updated_count} | تعذّر قراءتها: {still_failed}",
    )
    conn.commit()
    return {"checked": len(rows), "updated": updated_count, "still_failed": still_failed}
