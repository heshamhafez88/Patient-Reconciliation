import sqlite3
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from .database import create_backup, log_audit
from .importer import (
    _detect_header_row,
    _is_total_summary_row,
    _norm_id,
    _parse_amount_safe,
    _read_rows_from_bytes,
)


def preview_reconciliation(conn: sqlite3.Connection, content: bytes, filename: str) -> dict:
    """
    Compares uploaded Excel/CSV against existing active cases in SQLite WITHOUT modifying the DB.
    Never adds new patients from the uploaded file.
    """
    rows = _read_rows_from_bytes(content, filename)
    if not rows:
        raise ValueError("الملف المرفوع فارغ")

    header_idx, col_map, _ = _detect_header_row(rows)
    if "mrn" not in col_map:
        raise ValueError("لم يتم العثور على عمود رقم الملف (MRN) في ملف المطابقة")
    if "bal_to_be_paid" not in col_map:
        raise ValueError("لم يتم العثور على عمود المبلغ/الرصيد (Bal.to be paid أو الرصيد) في ملف المطابقة")

    def get_col(row: list, key: str):
        c = col_map.get(key)
        if c is None or c >= len(row):
            return None
        return row[c]

    file_by_key: Dict[Tuple[str, str], dict] = {}
    file_by_mrn: Dict[str, List[dict]] = {}
    total_file_data_rows = 0

    for row_idx, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue

        mrn = _norm_id(get_col(row, "mrn"))
        eps = _norm_id(get_col(row, "eps"))
        patient_name = str(get_col(row, "patient_name") or "").strip()
        amount, raw_amount, amount_missing = _parse_amount_safe(get_col(row, "bal_to_be_paid"))

        if _is_total_summary_row(mrn, eps, patient_name, has_amount=(not amount_missing or amount != 0)):
            continue
        if not mrn:
            continue
        if amount_missing:
            # Skip unparseable/empty amounts for balance matching
            continue

        total_file_data_rows += 1
        rec = {
            "row": row_idx,
            "mrn": mrn,
            "eps": eps or "",
            "patient_name": patient_name,
            "amount": round(float(amount), 2),
            "raw_amount": raw_amount,
        }
        if eps:
            file_by_key[(mrn, eps)] = rec
        file_by_mrn.setdefault(mrn, []).append(rec)

    # Load active non-total cases from SQLite
    db_cases = conn.execute(
        """
        SELECT * FROM cases
        WHERE is_deleted = 0 AND COALESCE(is_total_row, 0) = 0
        ORDER BY id ASC
        """
    ).fetchall()

    matched_file_keys = set()
    matched_file_rows = set()

    preview_items = []
    changed_count = 0
    unchanged_count = 0
    negative_count = 0
    suggested_count = 0
    unmatched_in_db_count = 0
    expected_newly_collected = 0.0

    for c in db_cases:
        mrn = (c["mrn"] or "").strip()
        eps = (c["eps"] or "").strip()
        if not mrn:
            unmatched_in_db_count += 1
            continue

        match_rec: Optional[dict] = None
        match_type = "exact"

        if eps and (mrn, eps) in file_by_key:
            match_rec = file_by_key[(mrn, eps)]
            matched_file_keys.add((mrn, eps))
            matched_file_rows.add(match_rec["row"])
        elif not eps and len(file_by_mrn.get(mrn, [])) == 1:
            match_rec = file_by_mrn[mrn][0]
            match_type = "suggested"
            matched_file_rows.add(match_rec["row"])
            if match_rec["eps"]:
                matched_file_keys.add((mrn, match_rec["eps"]))

        if not match_rec:
            unmatched_in_db_count += 1
            continue

        orig_bal = round(float(c["bal_to_be_paid"] or 0), 2)
        old_rem = round(float(c["remaining_amount"] or 0), 2)
        old_col = round(float(c["collected_amount"] or 0), 2)
        new_rem = round(float(match_rec["amount"]), 2)
        new_col = round(orig_bal - new_rem, 2)
        delta_col = round(new_col - old_col, 2)

        is_negative = new_rem > orig_bal
        is_unchanged = abs(new_rem - old_rem) < 0.01

        if is_unchanged:
            unchanged_count += 1
            continue

        note = ""
        suggested_status = c["followup_status"] or "قيد المتابعة"
        default_checked = False
        kind = "changed"

        if is_negative:
            kind = "negative"
            negative_count += 1
            note = f"فرق سالب يحتاج مراجعة (المتبقي الجديد أكبر من المستحق الأصلي بـ {new_rem - orig_bal:,.2f})"
            default_checked = False
        elif match_type == "suggested":
            suggested_count += 1
            kind = "suggested"
            note = f"مطابقة مقترحة (MRN فقط — الحلقة بالملف: {match_rec['eps'] or '-'})"
            if new_rem == 0:
                suggested_status = "تم السداد بالكامل"
                note += " | مقترح: تم السداد بالكامل"
            default_checked = False
        else:
            changed_count += 1
            expected_newly_collected += delta_col
            if new_rem == 0:
                suggested_status = "تم السداد بالكامل"
                note = "تم السداد بالكامل (الرصيد الجديد = 0)"
            elif new_col > 0 and suggested_status in (
                "قيد المتابعة",
                "تم التواصل",
                "وعد بالسداد",
                "تم مراجعة الرصيد",
            ):
                suggested_status = "تم السداد جزئياً"
                note = "سداد جزئي مكتشف بالمطابقة"
            else:
                note = "تحديث رصيد بالمطابقة"
            default_checked = True

        preview_items.append(
            {
                "case_id": c["id"],
                "mrn": mrn,
                "eps": eps or match_rec["eps"],
                "patient_name": c["patient_name"] or match_rec["patient_name"],
                "original_balance": orig_bal,
                "old_remaining": old_rem,
                "new_remaining": new_rem,
                "old_collected": old_col,
                "new_collected": new_col,
                "delta_collected": delta_col,
                "current_status": c["followup_status"] or "قيد المتابعة",
                "suggested_status": suggested_status,
                "kind": kind,
                "match_type": match_type,
                "note": note,
                "default_checked": default_checked,
            }
        )

    extra_in_file_count = max(0, total_file_data_rows - len(matched_file_rows))

    # Order preview: negative first, suggested second, exact changes third
    order_rank = {"negative": 0, "suggested": 1, "changed": 2}
    preview_items.sort(key=lambda x: (order_rank.get(x["kind"], 3), -abs(x["delta_collected"])))

    return {
        "filename": filename,
        "summary": {
            "total_file_rows": total_file_data_rows,
            "changed_count": changed_count,
            "suggested_count": suggested_count,
            "unchanged_count": unchanged_count,
            "negative_count": negative_count,
            "unmatched_in_db_count": unmatched_in_db_count,
            "extra_in_file_count": extra_in_file_count,
            "expected_newly_collected": round(expected_newly_collected, 2),
        },
        "items": preview_items,
    }


def apply_reconciliation(
    conn: sqlite3.Connection,
    *,
    filename: str,
    items: List[dict],
    username: str,
    display_name: str = "",
) -> dict:
    """
    Creates an automatic safety backup first, then applies ONLY approved reconciliation items.
    Records an Audit Log entry for every updated case.
    """
    if not items:
        return {"updated_count": 0, "safety_backup": "", "total_newly_collected": 0.0}

    safety = create_backup(prefix="pre_reconcile")
    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    updated_count = 0
    total_delta = 0.0

    for item in items:
        case_id = int(item.get("case_id"))
        row = conn.execute(
            "SELECT * FROM cases WHERE id = ? AND is_deleted = 0",
            (case_id,),
        ).fetchone()
        if not row:
            continue

        orig_bal = round(float(row["bal_to_be_paid"] or 0), 2)
        old_rem = round(float(row["remaining_amount"] or 0), 2)
        old_col = round(float(row["collected_amount"] or 0), 2)
        new_rem = round(float(item.get("new_remaining", old_rem)), 2)
        new_col = round(orig_bal - new_rem, 2)
        delta_col = round(new_col - old_col, 2)
        new_status = (item.get("suggested_status") or row["followup_status"] or "قيد المتابعة").strip()

        conn.execute(
            """
            UPDATE cases
            SET remaining_amount = ?,
                collected_amount = ?,
                followup_status = ?,
                updated_at = ?,
                updated_by = ?
            WHERE id = ?
            """,
            (new_rem, new_col, new_status, now_ts, username, case_id),
        )

        log_audit(
            conn,
            action="مطابقة وتحديث رصيد",
            category="payment",
            username=username,
            display_name=display_name,
            details=(
                f"ملف المطابقة: {filename} | "
                f"المتبقي: {old_rem:,.2f} ← {new_rem:,.2f} | "
                f"المحصّل: {old_col:,.2f} ← {new_col:,.2f} | "
                f"الحالة: {new_status}"
            ),
            case_id=case_id,
            mrn=row["mrn"] or "",
            eps=row["eps"] or "",
            amount_delta=delta_col,
            old_value=f"rem={old_rem:.2f}, col={old_col:.2f}",
            new_value=f"rem={new_rem:.2f}, col={new_col:.2f}",
        )
        updated_count += 1
        total_delta += delta_col

    log_audit(
        conn,
        action="اعتماد دفعة مطابقة أرصدة",
        category="import",
        username=username,
        display_name=display_name,
        details=(
            f"الملف: {filename} | تم تحديث {updated_count} حالة | "
            f"صافي الفرق المحصّل: {total_delta:+,.2f} | نسخة الأمان: {safety.name}"
        ),
    )
    conn.commit()

    return {
        "updated_count": updated_count,
        "safety_backup": safety.name,
        "total_newly_collected": round(total_delta, 2),
    }
