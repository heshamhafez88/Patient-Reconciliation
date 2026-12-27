import io
from datetime import datetime
from typing import List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


def _hex_to_fill(hex_color: str):
    c = (hex_color or "").strip().lstrip("#")
    if len(c) == 6 and c.lower() != "ffffff":
        return PatternFill(start_color=c.upper(), end_color=c.upper(), fill_type="solid")
    return None


def build_cases_excel(cases: List[dict], title: str = "تقرير متابعة مرضى التعهدات", category_colors: dict = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "حالات التعهدات"
    ws.views.sheetView[0].rightToLeft = True

    header_fill = PatternFill(start_color="0F4C81", end_color="0F4C81", fill_type="solid")
    sub_fill = PatternFill(start_color="E8F1F8", end_color="E8F1F8", fill_type="solid")
    total_fill = PatternFill(start_color="DCE7F2", end_color="DCE7F2", fill_type="solid")
    dup_fill = PatternFill(start_color="FFF4E5", end_color="FFF4E5", fill_type="solid")
    category_fills = {
        "وفاة": PatternFill(start_color="FDE8E8", end_color="FDE8E8", fill_type="solid"),
        "الهلال الأحمر": PatternFill(start_color="FFEDD5", end_color="FFEDD5", fill_type="solid"),
        "مضاعفات": PatternFill(start_color="FEF9C3", end_color="FEF9C3", fill_type="solid"),
        "شكوى": PatternFill(start_color="F3E8FF", end_color="F3E8FF", fill_type="solid"),
    }
    if category_colors:
        for cat_name, bg_hex in category_colors.items():
            f = _hex_to_fill(bg_hex)
            if f is not None:
                category_fills[cat_name] = f
            elif cat_name in category_fills:
                del category_fills[cat_name]

    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    has_discounts = any(float(c.get("discount") or 0) > 0.005 for c in cases)

    headers = [
        "م",
        "MRN",
        "EPS",
        "اسم المريض",
        "تاريخ الدخول",
        "تاريخ الخروج",
        "سنة الخروج",
        "شهر الخروج",
        "التصنيف",
        "المبلغ المستحق",
        "المبلغ المحصّل",
    ]
    if has_discounts:
        headers.append("الخصم")
    headers.extend([
        "المبلغ المتبقي",
        "حالة المتابعة",
        "تكرار MRN",
        "آخر تواصل",
        "المتابعة القادمة",
        "الموظف المسؤول",
        "الملاحظات",
        "رقم الجوال",
    ])

    last_col = get_column_letter(len(headers))
    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = title
    ws["A1"].font = Font(name="Tahoma", size=14, bold=True, color="0F4C81")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws["A1"].fill = sub_fill
    ws.row_dimensions[1].height = 30

    ws.merge_cells(f"A2:{last_col}2")
    ws["A2"] = f"تاريخ التصدير: {datetime.now().strftime('%Y-%m-%d %H:%M')} | عدد السجلات: {len(cases)}"
    ws["A2"].font = Font(name="Tahoma", size=10, color="334155")
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 20

    ws.row_dimensions[3].height = 26
    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=3, column=col_idx, value=h)
        cell.font = Font(name="Tahoma", size=10, bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border

    total_bal = 0.0
    total_col = 0.0
    total_disc = 0.0
    total_rem = 0.0
    col_shift = 1 if has_discounts else 0

    for i, c in enumerate(cases, start=1):
        row_idx = i + 3
        bal = float(c.get("bal_to_be_paid") or 0)
        col = float(c.get("collected_amount") or 0)
        disc = float(c.get("discount") or 0)
        rem = float(c.get("remaining_amount") or 0)
        total_bal += bal
        total_col += col
        total_disc += disc
        total_rem += rem
        dup_cnt = int(c.get("mrn_count") or 1)
        dup_label = f"مكرر ({dup_cnt})" if dup_cnt > 1 else "فريد"
        cat_val = (c.get("category") or "تعهدات").strip()
        row_fill = category_fills.get(cat_val)

        values = [
            i,
            c.get("mrn", ""),
            c.get("eps", ""),
            c.get("patient_name", ""),
            c.get("adm_date", ""),
            c.get("disch_date", ""),
            c.get("disch_year"),
            c.get("disch_month"),
            cat_val,
            bal,
            col,
        ]
        if has_discounts:
            values.append(disc)
        values.extend([
            rem,
            c.get("followup_status", ""),
            dup_label,
            c.get("last_contact_date", ""),
            c.get("next_followup_date", ""),
            c.get("assigned_to", ""),
            c.get("notes", ""),
            c.get("phone", ""),
        ])
        num_cols = (10, 11, 12, 13) if has_discounts else (10, 11, 12)
        notes_col = 18 + col_shift
        dup_col = 14 + col_shift
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.font = Font(name="Tahoma", size=9.5, color="0F172A")
            cell.border = border
            cell.alignment = Alignment(
                horizontal="right" if col_idx in (4, notes_col) else "center",
                vertical="center",
                wrap_text=(col_idx == notes_col),
            )
            if row_fill is not None:
                cell.fill = row_fill
            if col_idx in num_cols:
                cell.number_format = "#,##0.00"
            if dup_cnt > 1 and col_idx == dup_col and row_fill is None:
                cell.fill = dup_fill
                cell.font = Font(name="Tahoma", size=9.5, bold=True, color="9A3412")

    # Totals row
    t_row = len(cases) + 4
    ws.cell(row=t_row, column=1, value="الإجمالي").font = Font(name="Tahoma", size=10, bold=True)
    ws.merge_cells(start_row=t_row, start_column=1, end_row=t_row, end_column=9)
    ws.cell(row=t_row, column=1).alignment = Alignment(horizontal="center", vertical="center")
    total_pairs = (
        ((10, round(total_bal, 2)), (11, round(total_col, 2)), (12, round(total_disc, 2)), (13, round(total_rem, 2)))
        if has_discounts
        else ((10, round(total_bal, 2)), (11, round(total_col, 2)), (12, round(total_rem, 2)))
    )
    for idx, val in total_pairs:
        cell = ws.cell(row=t_row, column=idx, value=val)
        cell.number_format = "#,##0.00"
        cell.font = Font(name="Tahoma", size=10, bold=True, color="0F4C81")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=t_row, column=col_idx)
        c.fill = total_fill
        c.border = border

    widths = [6, 12, 7, 30, 13, 13, 10, 10, 15, 15, 15]
    if has_discounts:
        widths.append(14)
    widths.extend([15, 20, 12, 13, 13, 16, 32, 16])
    for col_idx, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = w

    ws.freeze_panes = "A4"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
