import csv
import tempfile
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app import config, database
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    test_db = tmp_path / "test_patients.db"
    test_backups = tmp_path / "backups"
    test_backups.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "DB_PATH", test_db)
    monkeypatch.setattr(database, "DB_PATH", test_db)
    monkeypatch.setattr(config, "BACKUPS_DIR", test_backups)
    monkeypatch.setattr(database, "BACKUPS_DIR", test_backups)

    database.init_db(test_db)
    with TestClient(app) as c:
        yield c


def _login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}, r.json()["user"]


def test_default_admin_and_auth(client):
    # Unauthenticated access blocked
    assert client.get("/api/cases").status_code == 401
    # Wrong password blocked
    assert client.post("/api/auth/login", json={"username": "HISHAM", "password": "wrong"}).status_code == 401
    # Default admin login works
    headers, user = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    assert user["username"] == "HISHAM"
    assert user["display_name"] == "هشام مجدي"
    assert user["role"] == "admin"
    assert user["permissions"]["can_manage_users"] is True

    # Logout invalidates session
    r = client.post("/api/auth/logout", headers=headers)
    assert r.status_code == 200
    assert client.get("/api/cases", headers=headers).status_code == 401


def test_import_sample_csv_dates_duplicates_and_merge(client):
    headers, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    csv_path = Path(__file__).resolve().parent / "sample_data.csv"
    data = csv_path.read_bytes()

    r = client.post(
        "/api/import",
        headers=headers,
        files={"file": ("sample_data.csv", data, "text/csv")},
    )
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    # 85 patient rows + 1 bottom total row = 86 saved (zero non-empty rows dropped)
    assert rep["source_non_empty_rows"] == 86
    assert rep["saved_rows"] == 86
    assert rep["added"] == 86
    assert rep["updated"] == 0
    assert rep["skipped"] == 0
    assert len(rep["total_rows_detected"]) == 1
    assert rep["dates_fixed"] > 0

    # Check KPIs (total row excluded from KPI sums so totals are exact)
    res = client.get("/api/cases", headers=headers).json()
    k = res["kpis"]
    assert k["total_cases"] == 85
    assert k["unique_patients"] == 83
    assert k["duplicate_mrns"] == 2
    assert abs(k["total_due"] - 1145749.39) < 0.05

    cases_by_key = {(c["mrn"], c["eps"]): c for c in res["cases"] if not c["is_total_row"]}

    # Verify EVERY case has non-negative LOS
    for key, c in cases_by_key.items():
        assert c["los_days"] is not None and c["los_days"] >= 0, f"Bad LOS for {key}: {c}"

    # Verify specific reversed Excel dates
    c_763036 = cases_by_key[("763036", "1")]
    assert c_763036["adm_date"] == "2026-01-13"
    assert c_763036["disch_date"] == "2026-02-08"
    assert c_763036["los_days"] == 26
    assert c_763036["disch_month"] == 2
    assert c_763036["date_fixed"] == 1

    c_759790 = cases_by_key[("759790", "7")]
    assert c_759790["adm_date"] == "2026-02-05"
    assert c_759790["disch_date"] == "2026-02-18"
    assert c_759790["los_days"] == 13

    c_765493 = cases_by_key[("765493", "1")]
    assert c_765493["adm_date"] == "2026-02-09"
    assert c_765493["disch_date"] == "2026-02-11"
    assert c_765493["los_days"] == 2

    c_773739 = cases_by_key[("773739", "1")]
    assert c_773739["disch_date"] == "2026-06-03"
    assert c_773739["los_days"] == 10

    c_778733 = cases_by_key[("778733", "1")]
    assert c_778733["disch_date"] == "2026-08-04"
    assert c_778733["los_days"] == 7

    # Duplicate filter
    dups = client.get("/api/cases?duplicates_only=true", headers=headers).json()
    assert dups["kpis"]["total_cases"] == 4
    assert {c["mrn"] for c in dups["cases"]} == {"763928", "772133"}

    # Re-import same file -> all 85 regular cases skipped (total row added independently)
    r2 = client.post(
        "/api/import",
        headers=headers,
        files={"file": ("sample_data.csv", data, "text/csv")},
    )
    rep2 = r2.json()["report"]
    assert rep2["updated"] == 0
    assert rep2["skipped"] == 85

    # Follow-up update & audit log
    cid = c_763036["id"]
    upd = client.put(
        f"/api/cases/{cid}/followup",
        headers=headers,
        json={
            "followup_status": "تم السداد جزئياً",
            "collected_amount": 20000,
            "last_contact_date": "2026-12-20",
            "next_followup_date": "2026-12-30",
            "assigned_to": "أحمد علي",
            "notes": "دفعة أولى نقداً",
        },
    )
    assert upd.status_code == 200
    assert abs(upd.json()["case"]["remaining_amount"] - (78386.69 - 20000)) < 0.01

    detail = client.get(f"/api/cases/{cid}", headers=headers).json()
    assert len(detail["audit_logs"]) >= 1
    assert detail["audit_logs"][0]["username"] == "HISHAM"

    # Excel export
    exp = client.get("/api/export/excel", headers=headers)
    assert exp.status_code == 200
    assert len(exp.content) > 2000


def test_rbac_permissions(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    # Create collector with only edit & export
    r_col = client.post(
        "/api/users",
        headers=admin_h,
        json={
            "username": "col1",
            "display_name": "موظف تحصيل 1",
            "password": "Password1",
            "role": "collector",
            "can_import": False,
            "can_edit_followup": True,
            "can_print": False,
            "can_export": True,
        },
    )
    assert r_col.status_code == 200

    # Create readonly user
    r_ro = client.post(
        "/api/users",
        headers=admin_h,
        json={
            "username": "viewer1",
            "display_name": "مشاهد 1",
            "password": "Password1",
            "role": "readonly",
        },
    )
    assert r_ro.status_code == 200

    col_h, _ = _login(client, "col1", "Password1")
    ro_h, _ = _login(client, "viewer1", "Password1")

    # Collector checks
    assert client.get("/api/cases", headers=col_h).status_code == 200
    assert client.get("/api/export/excel", headers=col_h).status_code == 200
    assert client.get("/api/print/check", headers=col_h).status_code == 403
    assert client.get("/api/users", headers=col_h).status_code == 403
    assert client.get("/api/backup/list", headers=col_h).status_code == 403
    assert client.post(
        "/api/import",
        headers=col_h,
        files={"file": ("a.csv", b"MRN,EPS\n1,1\n", "text/csv")},
    ).status_code == 403

    # Readonly checks
    assert client.get("/api/cases", headers=ro_h).status_code == 200
    assert client.get("/api/export/excel", headers=ro_h).status_code == 403
    assert client.get("/api/print/check", headers=ro_h).status_code == 403
    assert client.get("/api/users", headers=ro_h).status_code == 403
    assert client.put(
        "/api/cases/1/followup",
        headers=ro_h,
        json={"followup_status": "تم التواصل", "collected_amount": 0},
    ).status_code == 403

    # Admin logout-all revokes collector & readonly sessions
    r_la = client.post("/api/auth/logout-all", headers=admin_h)
    assert r_la.status_code == 200
    assert r_la.json()["revoked_count"] >= 2
    assert client.get("/api/cases", headers=col_h).status_code == 401
    assert client.get("/api/cases", headers=ro_h).status_code == 401


def test_category_and_notes_quick_update_and_filter(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    csv_path = Path(__file__).resolve().parent / "sample_data.csv"
    client.post(
        "/api/import",
        headers=admin_h,
        files={"file": ("sample_data.csv", csv_path.read_bytes(), "text/csv")},
    )

    cases = client.get("/api/cases", headers=admin_h).json()["cases"]
    c1, c2, c3, c4 = cases[0]["id"], cases[1]["id"], cases[2]["id"], cases[3]["id"]

    # Update category & notes via PATCH /quick
    r1 = client.patch(f"/api/cases/{c1}/quick", headers=admin_h, json={"category": "وفاة", "notes": "توفي المريض رحمه الله"})
    assert r1.status_code == 200
    assert r1.json()["case"]["category"] == "وفاة"
    assert r1.json()["case"]["notes"] == "توفي المريض رحمه الله"

    assert client.patch(f"/api/cases/{c2}/quick", headers=admin_h, json={"category": "الهلال الأحمر"}).status_code == 200
    assert client.patch(f"/api/cases/{c3}/quick", headers=admin_h, json={"category": "مضاعفات"}).status_code == 200
    assert client.patch(f"/api/cases/{c4}/quick", headers=admin_h, json={"category": "شكوى"}).status_code == 200

    # Check category counts & filtering
    all_res = client.get("/api/cases", headers=admin_h).json()
    cc = all_res["category_counts"]
    assert cc["وفاة"] == 1
    assert cc["الهلال الأحمر"] == 1
    assert cc["مضاعفات"] == 1
    assert cc["شكوى"] == 1
    assert cc["تعهدات"] == 81

    death_only = client.get("/api/cases?category=وفاة", headers=admin_h).json()["cases"]
    assert len(death_only) == 1
    assert death_only[0]["id"] == c1

    complaint_only = client.get("/api/cases?category=شكوى", headers=admin_h).json()["cases"]
    assert len(complaint_only) == 1
    assert complaint_only[0]["id"] == c4

    # Check audit log recorded both changes with username
    detail = client.get(f"/api/cases/{c1}", headers=admin_h).json()
    assert any("وفاة" in l["details"] and l["username"] == "HISHAM" for l in detail["audit_logs"])
    assert any("توفي المريض" in l["details"] for l in detail["audit_logs"])

    # Readonly cannot use PATCH /quick
    client.post(
        "/api/users",
        headers=admin_h,
        json={"username": "ro_cat", "display_name": "مشاهد", "password": "Password1", "role": "readonly"},
    )
    ro_h, _ = _login(client, "ro_cat", "Password1")
    assert client.patch(f"/api/cases/{c1}/quick", headers=ro_h, json={"category": "تعهدات"}).status_code == 403

    # Export Excel includes التصنيف & الملاحظات (no الحالة الخاصة)
    import io, openpyxl
    exp = client.get("/api/export/excel", headers=admin_h)
    assert exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exp.content))
    headers = [c.value for c in wb.active[3]]
    assert "التصنيف" in headers
    assert "الملاحظات" in headers
    assert "الحالة الخاصة" not in headers


def test_hijri_conversion_and_reset_data(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    csv_content = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف\n"
        "900001,1,HIJRI DMY,15/08/1447,18/08/1447,5000,تعهدات\n"
        "900002,1,HIJRI ISO,1447-08-15,1447-08-20,3000,وفاة\n"
        "900003,1,HIJRI ARABIC,١٥/٠٨/١٤٤٧,٢٠/٠٨/١٤٤٧,2000,شكوى\n"
        "900004,1,BAD DATE,not-a-date,also-bad,1000,تعهدات\n"
    ).encode("utf-8")

    r = client.post(
        "/api/import",
        headers=admin_h,
        files={"file": ("hijri_test.csv", csv_content, "text/csv")},
    )
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["added"] == 4
    assert rep["hijri_converted"] == 6
    assert len(rep["unparsed_dates"]) == 1
    assert rep["unparsed_dates"][0]["mrn"] == "900004"

    cases = {c["mrn"]: c for c in client.get("/api/cases", headers=admin_h).json()["cases"]}
    # 15/08/1447 Umm al-Qura -> 2026-02-03 Gregorian
    assert cases["900001"]["adm_date"] == "2026-02-03"
    assert cases["900001"]["disch_date"] == "2026-02-06"
    assert cases["900001"]["los_days"] == 3
    assert cases["900001"]["disch_year"] == 2026
    assert cases["900001"]["disch_month"] == 2

    assert cases["900002"]["adm_date"] == "2026-02-03"
    assert cases["900002"]["disch_date"] == "2026-02-08"
    assert cases["900002"]["los_days"] == 5

    assert cases["900003"]["adm_date"] == "2026-02-03"
    assert cases["900003"]["disch_date"] == "2026-02-08"

    # Reset data requires confirmation text "مسح"
    assert client.post("/api/admin/reset-data", headers=admin_h, json={"confirm_text": "no"}).status_code == 400

    # Non-admin blocked
    client.post(
        "/api/users",
        headers=admin_h,
        json={"username": "ro_rst", "display_name": "مشاهد", "password": "Password1", "role": "readonly"},
    )
    ro_h, _ = _login(client, "ro_rst", "Password1")
    assert client.post("/api/admin/reset-data", headers=ro_h, json={"confirm_text": "مسح"}).status_code == 403

    # Admin reset clears cases & preserves users
    rst = client.post("/api/admin/reset-data", headers=admin_h, json={"confirm_text": "مسح"})
    assert rst.status_code == 200
    assert rst.json()["deleted_cases"] == 4
    assert client.get("/api/cases", headers=admin_h).json()["kpis"]["total_cases"] == 0
    assert len(client.get("/api/users", headers=admin_h).json()["users"]) == 2

    # Also test DELETE /api/cases/reset-all endpoint directly
    client.post(
        "/api/import",
        headers=admin_h,
        files={"file": ("hijri_test2.csv", csv_content, "text/csv")},
    )
    assert client.delete("/api/cases/reset-all?confirm_text=حذف", headers=ro_h).status_code == 403
    assert client.delete("/api/cases/reset-all?confirm_text=wrong", headers=admin_h).status_code == 400
    d_rst = client.delete("/api/cases/reset-all?confirm_text=DELETE&create_backup=true", headers=admin_h)
    assert d_rst.status_code == 200
    assert d_rst.json()["deleted_cases"] == 4
    assert d_rst.json()["safety_backup"].startswith("pre_reset_")
    assert client.get("/api/cases", headers=admin_h).json()["kpis"]["total_cases"] == 0
    assert len(client.get("/api/users", headers=admin_h).json()["users"]) == 2


def test_zero_drop_incomplete_rows_and_extra_cols(client):
    import json
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    csv_content = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف,رقم الجوال\n"
        ",1,NO MRN ONE,15/01/2026,18/01/2026,500,تعهدات,0501111111\n"
        ",2,NO MRN TWO,16/01/2026,19/01/2026,700,تعهدات,0502222222\n"
        "888001,,NO EPS,bad-date,,غير محدد,شكوى,0503333333\n"
        ",,,,,,,\n"
        "888002,1,FULL ROW,10/02/2026,12/02/2026,1200,تعهدات,0504444444\n"
    ).encode("utf-8")

    r = client.post(
        "/api/import",
        headers=admin_h,
        files={"file": ("messy.csv", csv_content, "text/csv")},
    )
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["source_non_empty_rows"] == 4
    assert rep["saved_rows"] == 4
    assert rep["empty_skipped"] == 1
    assert rep["missing_data_count"] == 3
    assert rep["missing_mrn_count"] == 2
    assert rep["missing_date_count"] == 1
    assert rep["missing_amount_count"] == 1

    all_cases = client.get("/api/cases", headers=admin_h).json()["cases"]
    assert len(all_cases) == 4

    # Both missing-MRN rows stored independently with NULL mrn
    no_mrn = [c for c in all_cases if c["mrn"] is None]
    assert len(no_mrn) == 2

    # Phone column is now automatically mapped directly into `phone` field
    full_row = next(c for c in all_cases if c["mrn"] == "888002")
    assert full_row["phone"] == "0504444444"

    # Bad date & non-numeric amount preserved safely
    bad_row = next(c for c in all_cases if c["mrn"] == "888001")
    assert bad_row["raw_adm_date"] == "bad-date"
    assert bad_row["raw_amount"] == "غير محدد"
    assert bad_row["bal_to_be_paid"] == 0
    assert bad_row["followup_status"] == "تحتاج مراجعة تاريخ"

    # Filter by missing_only
    missing = client.get("/api/cases?missing_only=true", headers=admin_h).json()
    assert len(missing["cases"]) == 3
    assert missing["kpis"]["missing_data_count"] == 3


def test_excel_serial_dates_and_reports_summary(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    csv_content = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف\n"
        "777001,1,SERIAL ONE,44411,44536,10000,تعهدات\n"
        "777002,,SERIAL TWO,,45472,0,تعهدات\n"
        "777003,1,SERIAL THREE,45664,45868.0,25000,وفاة\n"
    ).encode("utf-8")

    r = client.post("/api/import", headers=admin_h, files={"file": ("serial.csv", csv_content, "text/csv")})
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["added"] == 3
    assert len(rep["unparsed_dates"]) == 0

    cases_res = client.get("/api/cases", headers=admin_h)
    assert cases_res.status_code == 200
    by_mrn = {c["mrn"]: c for c in cases_res.json()["cases"]}
    # 44411 -> 2021-08-03, 44536 -> 2021-12-06
    assert by_mrn["777001"]["adm_date"] == "2021-08-03"
    assert by_mrn["777001"]["disch_date"] == "2021-12-06"
    assert by_mrn["777001"]["disch_year"] == 2021
    assert by_mrn["777001"]["disch_month"] == 12
    # 45472 -> 2024-06-29
    assert by_mrn["777002"]["disch_date"] == "2024-06-29"
    assert by_mrn["777002"]["disch_year"] == 2024
    # 45664 -> 2025-01-07, 45868 -> 2025-07-30
    assert by_mrn["777003"]["adm_date"] == "2025-01-07"
    assert by_mrn["777003"]["disch_date"] == "2025-07-30"

    # reports_summary must return 200 (was crashing on sqlite3.Row.get)
    rs = client.get("/api/reports/summary", headers=admin_h)
    assert rs.status_code == 200, rs.text
    assert len(rs.json()["monthly"]) >= 3


def test_numeric_sort_remaining_and_export(client):
    import io, openpyxl
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    csv_content = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف\n"
        "100001,1,ZAYED,10/01/2026,12/01/2026,9000,تعهدات\n"
        "100002,1,AHMED,15/01/2026,18/01/2026,100000,تعهدات\n"
        "100003,1,MONA,05/01/2026,06/01/2026,0,تعهدات\n"
        "100004,1,SARA,20/01/2026,22/01/2026,500,تعهدات\n"
        ",,,,,109500,\n"
    ).encode("utf-8")
    r = client.post("/api/import", headers=admin_h, files={"file": ("sort_test.csv", csv_content, "text/csv")})
    assert r.status_code == 200

    # Default sort: remaining DESC numeric (100000, 9000, 500, 0, TOTAL)
    cases = client.get("/api/cases", headers=admin_h).json()["cases"]
    assert [c["mrn"] for c in cases] == ["100002", "100001", "100004", "100003", None]
    assert cases[-1]["is_total_row"] == 1

    # remaining ASC numeric (500, 9000, 100000, 0, TOTAL)
    cases_asc = client.get("/api/cases?sort_by=remaining&sort_dir=asc", headers=admin_h).json()["cases"]
    assert [c["mrn"] for c in cases_asc] == ["100004", "100001", "100002", "100003", None]

    # patient_name ASC
    cases_name = client.get("/api/cases?sort_by=patient_name&sort_dir=asc", headers=admin_h).json()["cases"]
    assert [c["patient_name"] for c in cases_name[:4]] == ["AHMED", "MONA", "SARA", "ZAYED"]

    # Export Excel respects sort order
    exp = client.get("/api/export/excel?sort_by=remaining&sort_dir=asc", headers=admin_h)
    assert exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exp.content))
    mrns_xlsx = [wb.active.cell(row=i, column=2).value for i in range(4, 8)]
    assert mrns_xlsx == ["100004", "100001", "100002", "100003"]


def test_complete_missing_data_manual_create_and_lan_info(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    # Create incomplete case manually
    c_res = client.post(
        "/api/cases",
        headers=admin_h,
        json={"mrn": "", "eps": "", "patient_name": "مريض جديد", "bal_to_be_paid": 0, "category": "شكوى"},
    )
    assert c_res.status_code == 200, c_res.text
    cid = c_res.json()["case"]["id"]
    assert c_res.json()["case"]["has_missing_data"] == 1

    # Complete all missing fields with Hijri dates
    u_res = client.put(
        f"/api/cases/{cid}/followup",
        headers=admin_h,
        json={
            "mrn": "555111",
            "eps": "2",
            "patient_name": "مريض مكتمل",
            "adm_date": "15/08/1447",
            "disch_date": "18/08/1447",
            "bal_to_be_paid": 15000,
            "collected_amount": 5000,
            "followup_status": "تم السداد جزئياً",
            "category": "شكوى",
            "notes": "تم استكمال البيانات",
        },
    )
    assert u_res.status_code == 200, u_res.text
    uc = u_res.json()["case"]
    assert uc["has_missing_data"] == 0
    assert uc["adm_date"] == "2026-02-03"
    assert uc["disch_date"] == "2026-02-06"
    assert uc["disch_year"] == 2026
    assert uc["disch_month"] == 2
    assert uc["remaining_amount"] == 10000

    # Summary includes top_remaining & by_category
    rs = client.get("/api/reports/summary", headers=admin_h).json()
    assert len(rs["top_remaining"]) == 1
    assert rs["top_remaining"][0]["id"] == cid
    assert any(x["category"] == "شكوى" and x["total_remaining"] == 10000 for x in rs["by_category"])

    # LAN network info endpoint (Admin only)
    ni = client.get("/api/system/network-info", headers=admin_h)
    assert ni.status_code == 200
    assert ni.json()["lan_url"].startswith("http://")
    client.post(
        "/api/users",
        headers=admin_h,
        json={"username": "ro_lan", "display_name": "مشاهد", "password": "Password1", "role": "readonly"},
    )
    ro_h, _ = _login(client, "ro_lan", "Password1")
    assert client.get("/api/system/network-info", headers=ro_h).status_code == 403


def test_reviewed_balance_status(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    c = client.post(
        "/api/cases",
        headers=admin_h,
        json={"mrn": "333444", "eps": "1", "patient_name": "اختبار مراجعة الرصيد", "bal_to_be_paid": 8000, "followup_status": "تم مراجعة الرصيد"},
    )
    assert c.status_code == 200, c.text
    cid = c.json()["case"]["id"]
    assert c.json()["case"]["followup_status"] == "تم مراجعة الرصيد"

    filtered = client.get("/api/cases?followup_status=تم مراجعة الرصيد", headers=admin_h).json()["cases"]
    assert len(filtered) == 1 and filtered[0]["id"] == cid

    rs = client.get("/api/reports/summary", headers=admin_h).json()
    assert any(s["status"] == "تم مراجعة الرصيد" and s["count"] == 1 for s in rs["by_status"])


def test_phone_field_excel_cols_and_can_edit_category_rbac(client):
    import io, openpyxl
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    c = client.post(
        "/api/cases",
        headers=admin_h,
        json={"mrn": "444555", "eps": "1", "patient_name": "مريض الجوال", "bal_to_be_paid": 3000, "phone": "0551234567"},
    )
    assert c.status_code == 200, c.text
    cid = c.json()["case"]["id"]
    assert c.json()["case"]["phone"] == "0551234567"

    # Search by phone
    s = client.get("/api/cases?search=0551234567", headers=admin_h).json()["cases"]
    assert len(s) == 1 and s[0]["id"] == cid

    # Export Excel has رقم الجوال and NO مدة الإقامة
    exp = client.get("/api/export/excel", headers=admin_h)
    wb = openpyxl.load_workbook(io.BytesIO(exp.content))
    headers = [cell.value for cell in wb.active[3]]
    assert "رقم الجوال" in headers
    assert "مدة الإقامة (يوم)" not in headers
    assert headers.index("رقم الجوال") == headers.index("الملاحظات") + 1

    # Collector WITHOUT can_edit_category (default False)
    u = client.post(
        "/api/users",
        headers=admin_h,
        json={
            "username": "col_nocat",
            "display_name": "محصّل بدون تصنيف",
            "password": "Password1",
            "role": "collector",
            "can_edit_followup": True,
        },
    ).json()["user"]
    assert u["can_edit_category"] is False
    col_h, _ = _login(client, "col_nocat", "Password1")

    # Can edit phone & notes, CANNOT edit category (403)
    assert client.patch(f"/api/cases/{cid}/quick", headers=col_h, json={"phone": "0559998888"}).status_code == 200
    assert client.patch(f"/api/cases/{cid}/quick", headers=col_h, json={"category": "وفاة"}).status_code == 403
    assert client.put(
        f"/api/cases/{cid}/followup",
        headers=col_h,
        json={"followup_status": "تم التواصل", "collected_amount": 0, "category": "وفاة"},
    ).status_code == 403

    # Admin enables can_edit_category -> now succeeds
    assert client.put(f"/api/users/{u['id']}", headers=admin_h, json={"can_edit_category": True}).status_code == 200
    assert client.patch(f"/api/cases/{cid}/quick", headers=col_h, json={"category": "وفاة"}).status_code == 200


def test_dynamic_categories_crud_and_permission(client):
    import io, openpyxl
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    cats = client.get("/api/categories", headers=admin_h).json()["categories"]
    names = {c["name"] for c in cats}
    assert {"تعهدات", "وفاة", "الهلال الأحمر", "مضاعفات", "شكوى"}.issubset(names)

    # Collector without can_manage_categories blocked (403)
    client.post(
        "/api/users",
        headers=admin_h,
        json={"username": "col_cat", "display_name": "محصل", "password": "Password1", "role": "collector"},
    )
    col_h, _ = _login(client, "col_cat", "Password1")
    assert client.post("/api/categories", headers=col_h, json={"name": "خاص", "bg_color": "#e0f2fe", "border_color": "#0284c7"}).status_code == 403

    # Admin creates custom category
    cr = client.post("/api/categories", headers=admin_h, json={"name": "تأمين خاص", "bg_color": "#e0f2fe", "border_color": "#0284c7"})
    assert cr.status_code == 200, cr.text
    new_id = cr.json()["created_id"]

    # Create case with the new category
    case_res = client.post("/api/cases", headers=admin_h, json={"mrn": "999111", "eps": "1", "patient_name": "تأمين", "bal_to_be_paid": 2500, "category": "تأمين خاص"})
    assert case_res.status_code == 200
    cid = case_res.json()["case"]["id"]

    # Delete blocked while linked to a case
    assert client.delete(f"/api/categories/{new_id}", headers=admin_h).status_code == 400

    # Export Excel applies custom bg_color E0F2FE
    exp = client.get("/api/export/excel", headers=admin_h)
    wb = openpyxl.load_workbook(io.BytesIO(exp.content))
    assert wb.active.cell(row=4, column=1).fill.start_color.rgb.endswith("E0F2FE")

    # Rename updates linked cases automatically
    up = client.put(f"/api/categories/{new_id}", headers=admin_h, json={"name": "تأمين VIP"})
    assert up.status_code == 200
    assert client.get(f"/api/cases/{cid}", headers=admin_h).json()["case"]["category"] == "تأمين VIP"

    # Cannot delete default category
    def_cat = next(c for c in up.json()["categories"] if c["name"] == "تعهدات")
    assert client.delete(f"/api/categories/{def_cat['id']}", headers=admin_h).status_code == 400

    # Move case off & delete custom category succeeds
    client.patch(f"/api/cases/{cid}/quick", headers=admin_h, json={"category": "تعهدات"})
    assert client.delete(f"/api/categories/{new_id}", headers=admin_h).status_code == 200


def test_reconciliation_preview_and_apply(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    # Seed 5 cases in DB
    seed = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف\n"
        "1001,1,CASE A,10/01/2026,12/01/2026,10000,تعهدات\n"
        "1002,1,CASE B,10/01/2026,12/01/2026,5000,تعهدات\n"
        "1003,1,CASE C,10/01/2026,12/01/2026,3000,تعهدات\n"
        "1004,1,CASE D,10/01/2026,12/01/2026,2000,تعهدات\n"
        "1005,1,CASE E ONLY DB,10/01/2026,12/01/2026,7000,تعهدات\n"
    ).encode("utf-8")
    assert client.post("/api/import", headers=admin_h, files={"file": ("seed.csv", seed, "text/csv")}).status_code == 200

    # Non-authorized user blocked (403)
    client.post(
        "/api/users",
        headers=admin_h,
        json={"username": "ro_rec", "display_name": "مشاهد", "password": "Password1", "role": "readonly"},
    )
    ro_h, _ = _login(client, "ro_rec", "Password1")
    rec_file = (
        "MRN,EPS,Patient name,Bal.to be paid\n"
        "1001,1,CASE A,6000\n"
        "1002,1,CASE B,0\n"
        "1003,1,CASE C,4500\n"
        "1004,1,CASE D,2000\n"
        "9999,1,NEW EXTRA PATIENT,8888\n"
    ).encode("utf-8")
    assert client.post("/api/reconcile/preview", headers=ro_h, files={"file": ("rec.csv", rec_file, "text/csv")}).status_code == 403
    assert client.post("/api/reconcile/apply", headers=ro_h, json={"filename": "rec.csv", "items": []}).status_code == 403

    # Preview does NOT modify DB
    prev = client.post("/api/reconcile/preview", headers=admin_h, files={"file": ("rec.csv", rec_file, "text/csv")})
    assert prev.status_code == 200, prev.text
    s = prev.json()["summary"]
    assert s["changed_count"] == 2
    assert s["negative_count"] == 1
    assert s["unchanged_count"] == 1
    assert s["unmatched_in_db_count"] == 1
    assert s["extra_in_file_count"] == 1
    assert s["expected_newly_collected"] == 9000.0  # 4000 + 5000

    items = prev.json()["items"]
    by_mrn = {it["mrn"]: it for it in items}
    assert by_mrn["1001"]["new_collected"] == 4000
    assert by_mrn["1001"]["suggested_status"] == "تم السداد جزئياً"
    assert by_mrn["1002"]["new_collected"] == 5000
    assert by_mrn["1002"]["suggested_status"] == "تم السداد بالكامل"
    assert by_mrn["1003"]["kind"] == "negative"
    assert by_mrn["1003"]["default_checked"] is False

    # DB still untouched after preview
    db_before = client.get("/api/cases", headers=admin_h).json()["kpis"]
    assert db_before["total_cases"] == 5
    assert db_before["total_collected"] == 0.0

    # Apply ONLY default_checked items (A & B)
    approved = [it for it in items if it["default_checked"]]
    app_res = client.post("/api/reconcile/apply", headers=admin_h, json={"filename": "rec.csv", "items": approved})
    assert app_res.status_code == 200, app_res.text
    assert app_res.json()["updated_count"] == 2
    assert app_res.json()["safety_backup"].startswith("pre_reconcile_")
    assert app_res.json()["total_newly_collected"] == 9000.0

    # Verify DB state after apply (still 5 cases — extra patient NOT added!)
    after = client.get("/api/cases", headers=admin_h).json()
    assert after["kpis"]["total_cases"] == 5
    assert after["kpis"]["total_collected"] == 9000.0
    after_by_mrn = {c["mrn"]: c for c in after["cases"]}
    assert after_by_mrn["1001"]["remaining_amount"] == 6000
    assert after_by_mrn["1002"]["remaining_amount"] == 0
    assert after_by_mrn["1002"]["followup_status"] == "تم السداد بالكامل"
    assert after_by_mrn["1003"]["remaining_amount"] == 3000  # negative skipped!
    assert after_by_mrn["1005"]["remaining_amount"] == 7000  # untouched!


def test_new_three_rbac_permissions(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    # Create collector with default (all 3 new permissions False)
    u = client.post(
        "/api/users",
        headers=admin_h,
        json={
            "username": "col_restricted",
            "display_name": "محصل مقيد",
            "password": "Password1",
            "role": "collector",
            "can_edit_followup": True,
        },
    ).json()["user"]
    assert u["can_view_reports"] is False
    assert u["can_add_manual_case"] is False
    assert u["can_view_dashboard_kpis"] is False

    col_h, _ = _login(client, "col_restricted", "Password1")

    # 1) KPIs hidden (None) in GET /api/cases
    res_cases = client.get("/api/cases", headers=col_h).json()
    assert res_cases["kpis"] is None

    # 2) Monthly/yearly reports redacted on summary & 403 on periodic_only=true
    assert client.get("/api/reports/summary?periodic_only=true", headers=col_h).status_code == 403
    rs = client.get("/api/reports/summary", headers=col_h).json()
    assert rs["monthly"] == []
    assert rs["yearly"] == []

    # 3) Manual case creation blocked (403)
    assert client.post("/api/cases", headers=col_h, json={"patient_name": "test", "bal_to_be_paid": 100}).status_code == 403

    # Admin enables all 3 permissions -> now all work!
    upd = client.put(
        f"/api/users/{u['id']}",
        headers=admin_h,
        json={
            "can_view_reports": True,
            "can_add_manual_case": True,
            "can_view_dashboard_kpis": True,
        },
    )
    assert upd.status_code == 200
    assert client.get("/api/cases", headers=col_h).json()["kpis"] is not None
    assert client.get("/api/reports/summary?periodic_only=true", headers=col_h).status_code == 200
    assert client.post("/api/cases", headers=col_h, json={"mrn": "777888", "eps": "1", "patient_name": "مسموح", "bal_to_be_paid": 500}).status_code == 200


def test_can_edit_amounts_rbac(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    c = client.post(
        "/api/cases",
        headers=admin_h,
        json={"mrn": "500600", "eps": "1", "patient_name": "اختبار المبالغ", "bal_to_be_paid": 10000},
    ).json()["case"]
    cid = c["id"]

    # Collector WITHOUT can_edit_amounts (default False)
    u = client.post(
        "/api/users",
        headers=admin_h,
        json={
            "username": "col_noamt",
            "display_name": "محصل بدون مبالغ",
            "password": "Password1",
            "role": "collector",
            "can_edit_followup": True,
            "can_import": True,
        },
    ).json()["user"]
    assert u["can_edit_amounts"] is False
    col_h, _ = _login(client, "col_noamt", "Password1")

    # Can update status/phone/notes keeping same amounts
    ok_upd = client.put(
        f"/api/cases/{cid}/followup",
        headers=col_h,
        json={"followup_status": "تم التواصل", "collected_amount": 0, "bal_to_be_paid": 10000, "notes": "تم الاتصال"},
    )
    assert ok_upd.status_code == 200

    # Cannot change collected_amount or bal_to_be_paid (403)
    bad_col = client.put(
        f"/api/cases/{cid}/followup",
        headers=col_h,
        json={"followup_status": "تم السداد جزئياً", "collected_amount": 2000, "bal_to_be_paid": 10000},
    )
    assert bad_col.status_code == 403
    assert "المبالغ المالية" in bad_col.json()["detail"]

    bad_bal = client.put(
        f"/api/cases/{cid}/followup",
        headers=col_h,
        json={"followup_status": "تم التواصل", "collected_amount": 0, "bal_to_be_paid": 9000},
    )
    assert bad_bal.status_code == 403

    # Cannot use reconcile even with can_import=True when can_edit_amounts=False
    assert client.post("/api/reconcile/apply", headers=col_h, json={"filename": "r.csv", "items": []}).status_code == 403

    # Admin enables can_edit_amounts -> now succeeds!
    assert client.put(f"/api/users/{u['id']}", headers=admin_h, json={"can_edit_amounts": True}).status_code == 200
    assert client.put(
        f"/api/cases/{cid}/followup",
        headers=col_h,
        json={"followup_status": "تم السداد جزئياً", "collected_amount": 2000, "bal_to_be_paid": 10000},
    ).status_code == 200


def test_undo_last_import(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    # Non-admin blocked
    client.post(
        "/api/users",
        headers=admin_h,
        json={"username": "col_undo", "display_name": "محصل", "password": "Password1", "role": "collector", "can_import": True},
    )
    col_h, _ = _login(client, "col_undo", "Password1")
    assert client.get("/api/imports/last", headers=col_h).status_code == 403
    assert client.delete("/api/imports/last", headers=col_h).status_code == 403

    # Import batch 1 (2 cases)
    f1 = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف\n"
        "2001,1,BATCH1 A,10/01/2026,12/01/2026,1000,تعهدات\n"
        "2002,1,BATCH1 B,10/01/2026,12/01/2026,2000,تعهدات\n"
    ).encode("utf-8")
    r1 = client.post("/api/import", headers=admin_h, files={"file": ("batch1.csv", f1, "text/csv")})
    assert r1.status_code == 200
    assert r1.json()["report"]["batch_id"] >= 1
    assert r1.json()["report"]["backup_file"].startswith("pre_import_")

    # Import batch 2 (3 cases)
    f2 = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف\n"
        "3001,1,BATCH2 A,10/02/2026,12/02/2026,3000,تعهدات\n"
        "3002,1,BATCH2 B,10/02/2026,12/02/2026,4000,تعهدات\n"
        "3003,1,BATCH2 C,10/02/2026,12/02/2026,5000,تعهدات\n"
    ).encode("utf-8")
    r2 = client.post("/api/import", headers=admin_h, files={"file": ("batch2.csv", f2, "text/csv")})
    assert r2.status_code == 200

    # Verify preview of last import
    last = client.get("/api/imports/last", headers=admin_h).json()
    assert last["has_last"] is True
    assert last["batch"]["filename"] == "batch2.csv"
    assert last["linked_cases_count"] == 3
    assert last["linked_total_amount"] == 12000.0
    assert last["has_backup"] is True

    # Undo last import (delete_added)
    und = client.delete("/api/imports/last?mode=delete_added", headers=admin_h)
    assert und.status_code == 200, und.text
    assert und.json()["deleted_count"] == 3
    assert und.json()["safety_backup"].startswith("pre_undo_import_")

    # Batch 1 rows untouched, batch 2 rows completely removed!
    after_cases = client.get("/api/cases", headers=admin_h).json()["cases"]
    assert {c["mrn"] for c in after_cases} == {"2001", "2002"}

    # Next last import is now batch1.csv
    last2 = client.get("/api/imports/last", headers=admin_h).json()
    assert last2["batch"]["filename"] == "batch1.csv"


def test_import_phone_and_notes_mapping_and_preserve(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)

    # 1) Case-insensitive & spaced headers, leading zero, float .0, multiline notes
    csv1 = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف,  PHONE  ,  Remarks \n"
        '910001,1,PHONE ONE,10/01/2026,12/01/2026,5000,تعهدات,0501234567,"سطر أول\nسطر ثاني EN 123"\n'
        "910002,1,PHONE FLOAT,10/01/2026,12/01/2026,6000,تعهدات,512345678.0,ملاحظة أولية\n"
        "910003,1,EMPTY FIELDS,10/01/2026,12/01/2026,7000,تعهدات,,\n"
    ).encode("utf-8")

    r1 = client.post("/api/import", headers=admin_h, files={"file": ("pn1.csv", csv1, "text/csv")})
    assert r1.status_code == 200, r1.text
    rep1 = r1.json()["report"]
    assert rep1["phone_imported_count"] == 2
    assert rep1["notes_imported_count"] == 2
    assert rep1["phone_col_mapped"] is True
    assert rep1["phone_col_name"] == "PHONE"
    assert rep1["phone_samples"] == ["0501234567", "512345678"]
    assert rep1["notes_col_mapped"] is True

    by_mrn = {c["mrn"]: c for c in client.get("/api/cases", headers=admin_h).json()["cases"]}
    assert by_mrn["910001"]["phone"] == "0501234567"
    assert by_mrn["910001"]["notes"] == "سطر أول\nسطر ثاني EN 123"
    assert by_mrn["910002"]["phone"] == "512345678"
    assert by_mrn["910002"]["notes"] == "ملاحظة أولية"
    assert by_mrn["910003"]["phone"] == ""
    assert by_mrn["910003"]["notes"] == ""

    # 2) Re-import via /api/import with Arabic aliases:
    #    Normal Excel import MUST completely ignore any MRN already in the system (no update, no insert)
    #    and insert ONLY new MRNs linked to import_batch_id!
    csv2 = (
        "MRN,EPS,Patient name,Adm Date,Disch Date,Bal.to be paid,التصنيف,رقم الجوال,الملاحظات\n"
        "910001,1,PHONE ONE,10/01/2026,12/01/2026,9999,تعهدات,,\n"
        "910002,2,PHONE FLOAT NEW EPS,10/01/2026,12/01/2026,6000,تعهدات,0599999999,ملاحظة محدثة\n"
        "910004,1,BRAND NEW MRN,10/01/2026,12/01/2026,8000,تعهدات,0551112222,مريض جديد\n"
    ).encode("utf-8")

    r2 = client.post("/api/import", headers=admin_h, files={"file": ("pn2.csv", csv2, "text/csv")})
    assert r2.status_code == 200, r2.text
    rep2 = r2.json()["report"]
    assert rep2["added"] == 1
    assert rep2["updated"] == 0
    assert rep2["skipped"] == 2
    assert rep2["phone_imported_count"] == 1
    assert rep2["notes_imported_count"] == 1

    cases2 = client.get("/api/cases", headers=admin_h).json()["cases"]
    assert len(cases2) == 4
    by_mrn2 = {c["mrn"]: c for c in cases2}
    # Existing MRNs completely untouched!
    assert by_mrn2["910001"]["bal_to_be_paid"] == 5000.0
    assert by_mrn2["910001"]["phone"] == "0501234567"
    assert by_mrn2["910001"]["notes"] == "سطر أول\nسطر ثاني EN 123"
    assert by_mrn2["910002"]["phone"] == "512345678"
    assert by_mrn2["910002"]["notes"] == "ملاحظة أولية"
    # Brand new MRN inserted and linked to batch_id!
    assert by_mrn2["910004"]["phone"] == "0551112222"
    assert by_mrn2["910004"]["notes"] == "مريض جديد"
    assert by_mrn2["910004"]["import_batch_id"] == rep2["batch_id"]

    # 3) Reconciliation (/api/reconcile/*) MUST still match existing MRNs normally!
    rec_csv = (
        "MRN,EPS,Patient name,Bal.to be paid\n"
        "910001,1,PHONE ONE,3000\n"
        "999999,1,NOT IN SYSTEM,12345\n"
    ).encode("utf-8")
    rp = client.post("/api/reconcile/preview", headers=admin_h, files={"file": ("rec.csv", rec_csv, "text/csv")})
    assert rp.status_code == 200, rp.text
    p = rp.json()
    assert p["summary"]["changed_count"] == 1
    assert p["summary"]["extra_in_file_count"] == 1
    ra = client.post("/api/reconcile/apply", headers=admin_h, json={"filename": "rec.csv", "items": p["items"]})
    assert ra.status_code == 200, ra.text
    after_rec = {c["mrn"]: c for c in client.get("/api/cases", headers=admin_h).json()["cases"]}
    assert after_rec["910001"]["remaining_amount"] == 3000.0
    assert after_rec["910001"]["collected_amount"] == 2000.0
    assert "999999" not in after_rec


def test_discount_auto_calc_save_audit_and_rbac(client):
    import io, openpyxl

    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    # Create case with balance 29108.36
    c_res = client.post(
        "/api/cases",
        headers=admin_h,
        json={"mrn": "950001", "eps": "1", "patient_name": "مريض خصم", "bal_to_be_paid": 29108.36},
    )
    assert c_res.status_code == 200, c_res.text
    cid = c_res.json()["case"]["id"]

    # Case 1: collected=5119.30, remaining=20000.00 -> discount=3989.06
    u1 = client.put(
        f"/api/cases/{cid}/followup",
        headers=admin_h,
        json={
            "followup_status": "تم السداد جزئياً",
            "collected_amount": 5119.30,
            "remaining_amount": 20000.00,
        },
    )
    assert u1.status_code == 200, u1.text
    c1 = u1.json()["case"]
    assert c1["collected_amount"] == 5119.30
    assert c1["remaining_amount"] == 20000.00
    assert c1["discount"] == 3989.06

    # Verify Audit Log includes discount change
    logs = client.get(f"/api/cases/{cid}", headers=admin_h).json()["audit_logs"]
    assert any("الخصم" in (l.get("details") or "") and "3,989.06" in (l.get("details") or "") for l in logs)

    # Verify Excel export includes "الخصم" column when discount exists
    exp = client.get("/api/export/excel", headers=admin_h)
    assert exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exp.content))
    headers = [wb.active.cell(row=3, column=col).value for col in range(1, 22)]
    assert "الخصم" in headers

    # Case 2: negative discount (collected + remaining > bal) -> 400
    bad = client.put(
        f"/api/cases/{cid}/followup",
        headers=admin_h,
        json={
            "followup_status": "تم السداد جزئياً",
            "collected_amount": 15000.00,
            "remaining_amount": 20000.00,
        },
    )
    assert bad.status_code == 400

    # Case 3: collected=5119.30, remaining=23989.06 -> discount=0.00
    u2 = client.put(
        f"/api/cases/{cid}/followup",
        headers=admin_h,
        json={
            "followup_status": "تم السداد جزئياً",
            "collected_amount": 5119.30,
            "remaining_amount": 23989.06,
        },
    )
    assert u2.status_code == 200, u2.text
    assert u2.json()["case"]["discount"] == 0.0

    # Case 4: RBAC — collector WITHOUT can_edit_amounts cannot change remaining_amount / discount
    client.post(
        "/api/users",
        headers=admin_h,
        json={
            "username": "disc_col",
            "display_name": "موظف بدون مبالغ",
            "password": "Password1",
            "role": "collector",
            "can_edit_followup": True,
            "can_edit_amounts": False,
        },
    )
    col_h, _ = _login(client, "disc_col", "Password1")
    forb = client.put(
        f"/api/cases/{cid}/followup",
        headers=col_h,
        json={
            "followup_status": "تم السداد جزئياً",
            "collected_amount": 5119.30,
            "remaining_amount": 10000.00,
        },
    )
    assert forb.status_code == 403

    # Case 5: Incremental follow-up mode (relative to prev_remaining = 23989.06)
    #   new_paid = 10000.00, new_remaining = 10000.00 -> new_discount = 3989.06
    inc = client.put(
        f"/api/cases/{cid}/followup",
        headers=admin_h,
        json={
            "followup_status": "تم السداد جزئياً",
            "new_paid": 10000.00,
            "new_remaining": 10000.00,
        },
    )
    assert inc.status_code == 200, inc.text
    c_inc = inc.json()["case"]
    assert c_inc["collected_amount"] == 15119.30
    assert c_inc["remaining_amount"] == 10000.00
    assert c_inc["discount"] == 3989.06

    # No-change follow-up (new_paid=0, new_remaining=10000) preserves cumulative discount!
    inc2 = client.put(
        f"/api/cases/{cid}/followup",
        headers=admin_h,
        json={
            "followup_status": "تم التواصل",
            "new_paid": 0.00,
            "new_remaining": 10000.00,
        },
    )
    assert inc2.status_code == 200, inc2.text
    assert inc2.json()["case"]["discount"] == 3989.06
    assert inc2.json()["case"]["collected_amount"] == 15119.30

    # Incremental negative discount -> 400
    inc_bad = client.put(
        f"/api/cases/{cid}/followup",
        headers=admin_h,
        json={
            "followup_status": "تم السداد جزئياً",
            "new_paid": 6000.00,
            "new_remaining": 6000.00,
        },
    )
    assert inc_bad.status_code == 400

    # Incremental RBAC -> 403 for user without can_edit_amounts
    inc_forb = client.put(
        f"/api/cases/{cid}/followup",
        headers=col_h,
        json={
            "followup_status": "تم السداد جزئياً",
            "new_paid": 1000.00,
            "new_remaining": 9000.00,
        },
    )
    assert inc_forb.status_code == 403


def test_discount_attachment_upload_preview_delete_and_rbac(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    c_res = client.post(
        "/api/cases",
        headers=admin_h,
        json={"mrn": "960001", "eps": "1", "patient_name": "مريض مرفق خصم", "bal_to_be_paid": 5000},
    )
    assert c_res.status_code == 200
    cid = c_res.json()["case"]["id"]

    # Create readonly user (cannot upload/delete/scan, CAN preview)
    client.post(
        "/api/users",
        headers=admin_h,
        json={
            "username": "att_viewer",
            "display_name": "مشاهد مرفقات",
            "password": "Password1",
            "role": "readonly",
        },
    )
    ro_h, _ = _login(client, "att_viewer", "Password1")

    pdf_bytes = b"%PDF-1.4\n%test discount scan\n"
    assert client.post(
        f"/api/cases/{cid}/discount-attachment",
        headers=ro_h,
        files={"file": ("disc.pdf", pdf_bytes, "application/pdf")},
    ).status_code == 403
    assert client.post(f"/api/cases/{cid}/scan-discount", headers=ro_h).status_code == 403
    assert client.delete(f"/api/cases/{cid}/discount-attachment", headers=ro_h).status_code == 403

    # Admin uploads PDF successfully
    up = client.post(
        f"/api/cases/{cid}/discount-attachment",
        headers=admin_h,
        files={"file": ("approval.pdf", pdf_bytes, "application/pdf")},
    )
    assert up.status_code == 200, up.text
    c_up = up.json()["case"]
    assert c_up["discount_attachment_name"] == "approval.pdf"
    assert c_up["discount_attachment_uploaded_by"] == "HISHAM"
    saved_fname = c_up["discount_attachment_path"]
    assert saved_fname.startswith("MRN_960001_CASE_") and saved_fname.endswith(".pdf")

    # Viewer CAN preview
    prev = client.get(f"/api/cases/{cid}/discount-attachment", headers=ro_h)
    assert prev.status_code == 200
    assert prev.content == pdf_bytes
    assert "application/pdf" in prev.headers.get("content-type", "")

    # Reject unsupported extension
    bad = client.post(
        f"/api/cases/{cid}/discount-attachment",
        headers=admin_h,
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
    )
    assert bad.status_code == 400

    # Admin deletes attachment
    dl = client.delete(f"/api/cases/{cid}/discount-attachment", headers=admin_h)
    assert dl.status_code == 200
    assert dl.json()["case"]["discount_attachment_name"] is None
    assert client.get(f"/api/cases/{cid}/discount-attachment", headers=admin_h).status_code == 404

    # Audit log recorded upload and delete
    logs = client.get(f"/api/cases/{cid}", headers=admin_h).json()["audit_logs"]
    actions = [l["action"] for l in logs]
    assert "رفع مرفق ورقة الخصم" in actions
    assert "حذف مرفق ورقة الخصم" in actions


def test_negative_remaining_balance_allows_followup_save(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    c_res = client.post(
        "/api/cases",
        headers=admin_h,
        json={"mrn": "970001", "eps": "1", "patient_name": "مريض رصيد سالب", "bal_to_be_paid": 0},
    )
    assert c_res.status_code == 200
    cid = c_res.json()["case"]["id"]

    # Directly set negative remaining balance (-149.67) in test DB to simulate imported credit balance
    conn = database.get_db()
    conn.execute("UPDATE cases SET remaining_amount = -149.67, bal_to_be_paid = 0, collected_amount = 149.67 WHERE id = ?", (cid,))
    conn.commit()
    conn.close()

    # Save status, phone, and notes with new_paid=0 and new_remaining=-149.67
    upd = client.put(
        f"/api/cases/{cid}/followup",
        headers=admin_h,
        json={
            "followup_status": "تم مراجعة الرصيد",
            "new_paid": 0.0,
            "new_remaining": -149.67,
            "phone": "0551234567",
            "notes": "رصيد دائن تم مراجعته",
        },
    )
    assert upd.status_code == 200, upd.text
    case_out = upd.json()["case"]
    assert case_out["remaining_amount"] == -149.67
    assert case_out["discount"] == 0.0
    assert case_out["followup_status"] == "تم مراجعة الرصيد"
    assert case_out["phone"] == "0551234567"
    assert case_out["notes"] == "رصيد دائن تم مراجعته"


def test_multiple_case_attachments_upload_list_delete_and_rbac(client):
    admin_h, _ = _login(client, "HISHAM", config.DEFAULT_ADMIN_PASSWORD)
    c_res = client.post(
        "/api/cases",
        headers=admin_h,
        json={"mrn": "980001", "eps": "1", "patient_name": "مريض عدة مرفقات", "bal_to_be_paid": 12000},
    )
    assert c_res.status_code == 200
    cid = c_res.json()["case"]["id"]

    # Create readonly user (cannot upload/delete, CAN list & view)
    client.post(
        "/api/users",
        headers=admin_h,
        json={"username": "multi_ro", "display_name": "قارئ", "password": "Password1", "role": "readonly"},
    )
    ro_h, _ = _login(client, "multi_ro", "Password1")

    pdf_bytes = b"%PDF-1.4\n%doc1\n"
    jpg_bytes = b"\xff\xd8\xff\xe0testjpg"

    # Upload 2 files at once
    up1 = client.post(
        f"/api/cases/{cid}/attachments",
        headers=admin_h,
        files=[
            ("files", ("page1.jpg", jpg_bytes, "image/jpeg")),
            ("files", ("approval.pdf", pdf_bytes, "application/pdf")),
        ],
    )
    assert up1.status_code == 200, up1.text
    assert len(up1.json()["attachments"]) == 2
    assert len({a["file_path"] for a in up1.json()["attachments"]}) == 2

    # Upload a 3rd file later -> must APPEND without replacing!
    up2 = client.post(
        f"/api/cases/{cid}/attachments",
        headers=admin_h,
        files=[("files", ("page2.png", b"\x89PNGtest", "image/png"))],
    )
    assert up2.status_code == 200, up2.text
    atts = up2.json()["attachments"]
    assert len(atts) == 3

    # Main table reports attachments_count == 3
    case_row = next(c for c in client.get("/api/cases", headers=admin_h).json()["cases"] if c["id"] == cid)
    assert case_row["attachments_count"] == 3

    # Readonly CAN list and view, CANNOT delete
    ro_list = client.get(f"/api/cases/{cid}/attachments", headers=ro_h)
    assert ro_list.status_code == 200 and len(ro_list.json()["attachments"]) == 3
    target_id = atts[0]["id"]
    assert client.delete(f"/api/attachments/{target_id}", headers=ro_h).status_code == 403

    # Admin deletes ONLY 1 attachment -> 2 remain untouched!
    del_res = client.delete(f"/api/attachments/{target_id}", headers=admin_h)
    assert del_res.status_code == 200
    assert len(del_res.json()["attachments"]) == 2
    assert client.get(f"/api/attachments/{target_id}", headers=admin_h).status_code == 404
    assert client.get(f"/api/attachments/{atts[1]['id']}", headers=ro_h).status_code == 200
















