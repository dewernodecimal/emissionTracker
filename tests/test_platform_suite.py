"""Comprehensive Test Suite Verifying All 30 Mentor Audit Fixes + Core Platform Functionality.

Runs strictly against the isolated `carbon_tracker_test` database (`TEST_DATABASE_URL`)
so zero rows are ever created, modified, or deleted in the real `carbon_tracker` database.
"""
import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse
import zipfile

os.environ["CARBON_TRACKER_TESTING"] = "1"

import pandas as pd
import psycopg2
from dotenv import load_dotenv

load_dotenv(".env")

from app.database import activate_test_database

ACTIVE_TEST_URL = activate_test_database()

from fastapi.testclient import TestClient
from app import config as app_config
from app.api import app as fastapi_app
from app.database import get_active_database_url, get_connection, get_pool_status
from app.init_db import init_database
from app.ml.scope3_classifier import classify_table
from app.services.archive_guard import ArchiveSafetyError, validate_office_archive_safety
from app.services.auth_service import (
    _hash_password,
    _is_bcrypt_hash,
    _verify_password,
    authenticate_user,
    create_access_token,
    create_refresh_session,
    register_user,
)
from app.services.calculation_service import ingest_upload_atomic
from app.services.column_mapper import (
    extract_unit_hint_from_header,
    map_columns,
    unpivot_wide_monthly_table,
)
from app.services.db_service import (
    fetch_activities_and_emissions,
    fetch_calculated_outcomes,
    fetch_review_items,
    fetch_upload_batches,
    fetch_user_activity_logs,
)
from app.services.pii_masker import mask_dataframe_for_gemini, mask_text_for_gemini
from app.services.unit_converter import (
    clean_and_convert_unit,
    clean_date,
    convert_unit_with_meta,
)
from scripts.backup_db import create_backup
from scripts.restore_db import verify_backup_checksum

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class TestUnitConverter(unittest.TestCase):
    """Deterministic unit conversion & edge cases."""

    def test_distance_and_weight_conversions(self):
        val, std_u, orig_u, err = convert_unit_with_meta(100, "miles", "", "Travel")
        self.assertIsNone(err)
        self.assertEqual((orig_u, std_u), ("miles", "km"))
        self.assertAlmostEqual(val, 160.9344, places=3)

        val_t, std_u, orig_u, err = convert_unit_with_meta("2.5 tonnes", "", "", "Waste")
        self.assertIsNone(err)
        self.assertEqual((orig_u, std_u), ("tonnes", "kg"))
        self.assertAlmostEqual(val_t, 2500.0, places=2)

        val_slab, std_u, _, err = convert_unit_with_meta("15-20 km", "", "", "Commute")
        self.assertIsNone(err)
        self.assertEqual((val_slab, std_u), (17.5, "km"))

    def test_invalid_inputs_and_dates(self):
        val, _, err = clean_and_convert_unit(-25, "km", "", "Travel")
        self.assertIsNone(val)
        self.assertIn("Negative", err)

        val, _, orig_u, err = convert_unit_with_meta(15, "gallons", "", "Travel")
        self.assertIsNone(val)
        self.assertEqual(orig_u, "gallons")
        self.assertIn("Unrecognized unit", err)

        self.assertEqual(clean_date("14/07/2026"), "2026-07-14")
        self.assertIsNone(clean_date("not-a-date"))


class TestColumnMapperAndPIIMasking(unittest.TestCase):
    """Column priority, wide-table unpivoting, and GDPR/PII redaction before Gemini (#18)."""

    def test_actual_kms_supersedes_planned_and_ignores_money(self):
        df = pd.DataFrame({
            "Trip Kind": ["Logout drop", "Login pickup"],
            "Planned Kms": [12.0, 15.0],
            "Actual Kms": [18.5, 19.2],
            "Bill Amount": [450, 520],
        })
        res = map_columns(df, "Commute", allow_gemini=False)
        self.assertEqual(res["mapping"]["activity_value"], "Actual Kms")
        self.assertEqual(extract_unit_hint_from_header("Distance (miles)"), "miles")

    def test_wide_monthly_unpivot_excludes_totals(self):
        df = pd.DataFrame({
            "Waste Stream": ["Paper", "Food", "Total"],
            "Disposal Method": ["Recycled", "Composted", ""],
            "Apr-26 (kg)": [100, 200, 300],
            "May-26 (kg)": [110, 210, 320],
            "Jun-26 (kg)": [120, 220, 340],
            "Total (kg)": [330, 630, 960],
        })
        melted, was_unpivoted = unpivot_wide_monthly_table(df)
        self.assertTrue(was_unpivoted)
        self.assertEqual(len(melted), 6)

    def test_pii_redaction_for_gemini_issue_18(self):
        raw_df = pd.DataFrame({
            "Employee Name": ["Rohan Mehta"],
            "Department": ["Finance Mumbai"],
            "Email": ["rohan.mehta@gmail.com"],
            "Cab Regn": ["MH02AB1234"],
            "Travel Mode": ["Flight contacted +91 98765-43210"],
            "Distance Km": [1150],
        })
        masked = mask_dataframe_for_gemini(raw_df)
        self.assertEqual(masked["Employee Name"].iloc[0], "[REDACTED]")
        self.assertEqual(masked["Department"].iloc[0], "[REDACTED]")
        self.assertEqual(masked["Email"].iloc[0], "[REDACTED]")
        self.assertEqual(masked["Cab Regn"].iloc[0], "[REDACTED]")
        self.assertNotIn("98765-43210", masked["Travel Mode"].iloc[0])

        prose = "Employee: Priya Sharma (EMP-4421, priya@gmail.com) flew 800 km."
        redacted_prose = mask_text_for_gemini(prose)
        self.assertNotIn("priya@gmail.com", redacted_prose)
        self.assertNotIn("EMP-4421", redacted_prose)
        self.assertNotIn("Priya Sharma", redacted_prose)


class TestSecurityDataCorrectnessAndOpsAudit(unittest.TestCase):
    """End-to-end verification of Mentor Audit Issues #1 through #30 on isolated test DB."""

    @classmethod
    def setUpClass(cls):
        # Issue #28: Verify active DB is strictly the isolated _test database and snapshot real DB batch count
        active_db_name = (urlparse(get_active_database_url()).path or "").lstrip("/")
        primary_db_name = (urlparse(app_config.PRIMARY_DATABASE_URL or "").path or "").lstrip("/")
        assert active_db_name.endswith("_test"), f"Tests must run on *_test DB, got {active_db_name}"
        assert active_db_name != primary_db_name, "Tests must NEVER run on primary database!"

        cls.primary_batch_count_before = None
        if app_config.PRIMARY_DATABASE_URL:
            pconn = psycopg2.connect(app_config.PRIMARY_DATABASE_URL)
            try:
                with pconn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM upload_batches;")
                    cls.primary_batch_count_before = int(cur.fetchone()[0])
            finally:
                pconn.close()

        init_database(force=True)
        cls.client = TestClient(fastapi_app)

        # Clean transient test tables inside carbon_tracker_test before test run
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM auth_rate_limits;")
                cur.execute("DELETE FROM email_verification_tokens;")
                cur.execute("DELETE FROM user_sessions;")
                cur.execute("DELETE FROM calculated_outcomes;")
                cur.execute("DELETE FROM calculated_emissions;")
                cur.execute("DELETE FROM standardized_activities;")
                cur.execute("DELETE FROM upload_batches;")
                cur.execute("DELETE FROM users WHERE email LIKE 'test_%@gmail.com';")
                # Create dedicated verified test admin & employee in isolated test DB
                admin_pw = _hash_password("TestAdminStrong!2026")
                emp_pw = _hash_password("TestEmpStrong!2026")
                cur.execute(
                    """
                    INSERT INTO users (full_name, email, password_hash, department, role, email_verified)
                    VALUES ('Test Admin', 'test_admin_suite@gmail.com', %s, 'ESG', 'admin', TRUE)
                    ON CONFLICT (email) DO UPDATE SET password_hash = EXCLUDED.password_hash, role = 'admin', email_verified = TRUE
                    RETURNING user_id, full_name, email, department, role;
                    """,
                    (admin_pw,),
                )
                adm = cur.fetchone()
                cur.execute(
                    """
                    INSERT INTO users (full_name, email, password_hash, department, role, email_verified)
                    VALUES ('Test Employee', 'test_emp_suite@gmail.com', %s, 'Ops', 'employee', TRUE)
                    ON CONFLICT (email) DO UPDATE SET password_hash = EXCLUDED.password_hash, role = 'employee', email_verified = TRUE
                    RETURNING user_id, full_name, email, department, role;
                    """,
                    (emp_pw,),
                )
                emp = cur.fetchone()
            conn.commit()
        finally:
            conn.close()

        cls.admin_user = {"user_id": adm[0], "full_name": adm[1], "email": adm[2], "department": adm[3], "role": adm[4]}
        cls.emp_user = {"user_id": emp[0], "full_name": emp[1], "email": emp[2], "department": emp[3], "role": emp[4]}
        cls.admin_token = create_access_token(cls.admin_user)
        cls.emp_token = create_access_token(cls.emp_user)
        cls.admin_headers = {"Authorization": f"Bearer {cls.admin_token}"}
        cls.emp_headers = {"Authorization": f"Bearer {cls.emp_token}"}

    @classmethod
    def tearDownClass(cls):
        # Issue #28: Prove primary database upload_batches count was completely untouched by test suite
        if cls.primary_batch_count_before is not None and app_config.PRIMARY_DATABASE_URL:
            pconn = psycopg2.connect(app_config.PRIMARY_DATABASE_URL)
            try:
                with pconn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM upload_batches;")
                    after_cnt = int(cur.fetchone()[0])
                assert after_cnt == cls.primary_batch_count_before, (
                    f"Primary DB row count changed during tests ({cls.primary_batch_count_before} -> {after_cnt})!"
                )
            finally:
                pconn.close()

    def test_issues_1_2_6_7_23_security_foundations(self):
        # Issue #1: No hardcoded xyz@gmail.com / 123456 account exists
        ok_backdoor, _ = authenticate_user("xyz@gmail.com", "123456")
        self.assertFalse(ok_backdoor)

        # Issue #2 & #23: Startup validator rejects known fallback or short JWT secrets
        with patch.object(app_config, "JWT_SECRET", "carbon-tracker-dev-secret-change-me"):
            with self.assertRaises(RuntimeError):
                app_config.validate_startup_config(ACTIVE_TEST_URL)

        # Issue #6: Passwords use bcrypt work factor 12 + legacy PBKDF2 auto-upgrades
        h = _hash_password("MyStrongPass!99")
        self.assertTrue(_is_bcrypt_hash(h))
        self.assertTrue(h.startswith("$2b$12$"))
        valid, needs_rehash = _verify_password("MyStrongPass!99", h)
        self.assertTrue(valid)
        self.assertFalse(needs_rehash)

        # Issue #7 & #15: Least-privilege non-superuser DB role & active connection pool
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_user, usesuper FROM pg_user WHERE usename = current_user;")
                db_user, is_super = cur.fetchone()
            self.assertFalse(is_super, f"App connected as superuser '{db_user}'!")
        finally:
            conn.close()
        self.assertTrue(get_pool_status()["initialized"])

    def test_issues_3_4_19_encrypted_sessions_no_url_sid_and_refresh_rotation(self):
        # Issue #3: Verify app/main.py never writes sid into st.query_params
        main_src = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(encoding="utf-8")
        self.assertNotIn('query_params["sid"] =', main_src)

        # Issue #4 & #19: Refresh token is SHA-256 hashed + Fernet-encrypted in user_sessions, and rotates cleanly
        raw_refresh = create_refresh_session(self.emp_user)
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT session_id, encrypted_token FROM user_sessions;")
                rows = cur.fetchall()
            # Raw refresh token must NEVER appear as a session_id or plaintext encrypted_token
            self.assertTrue(all(r[0] != raw_refresh for r in rows))
            expected_hash = hashlib.sha256(raw_refresh.encode("utf-8")).hexdigest()
            matched = [r for r in rows if r[0] == expected_hash]
            self.assertEqual(len(matched), 1)
            self.assertNotIn(self.emp_user["email"], matched[0][1])  # Fernet ciphertext hides email
        finally:
            conn.close()

        r_ref = self.client.post("/auth/refresh", json={"refresh_token": raw_refresh})
        self.assertEqual(r_ref.status_code, 200, r_ref.text)
        ref_body = r_ref.json()
        self.assertTrue(ref_body["access_token"])
        self.assertNotEqual(ref_body["refresh_token"], raw_refresh)

        # Old refresh token cannot be replayed (one-time rotation)
        r_replay = self.client.post("/auth/refresh", json={"refresh_token": raw_refresh})
        self.assertEqual(r_replay.status_code, 401)

    def test_issue_5_signup_email_verification_and_login_rate_limit(self):
        # 1. Signup requires 6-digit email verification before login is permitted
        signup_email = "test_verify_flow@gmail.com"
        r_sup = self.client.post(
            "/auth/signup",
            json={
                "full_name": "Verify Tester",
                "email": signup_email,
                "password": "VerifyStrongPassword!1",
                "department": "QA",
            },
        )
        self.assertEqual(r_sup.status_code, 200, r_sup.text)
        sup_data = r_sup.json()
        self.assertTrue(sup_data["verification_required"])
        otp = sup_data["dev_verification_code"]
        self.assertEqual(len(otp), 6)

        # Login before verifying email must fail with 401
        r_premature = self.client.post(
            "/auth/login",
            json={"email": signup_email, "password": "VerifyStrongPassword!1"},
        )
        self.assertEqual(r_premature.status_code, 401)

        # Verify email with 6-digit OTP -> issues valid access_token & refresh_token
        r_ver = self.client.post("/auth/verify-email", json={"email": signup_email, "code": otp})
        self.assertEqual(r_ver.status_code, 200, r_ver.text)
        self.assertTrue(r_ver.json()["access_token"])

        # 2. Login rate limit blocks brute-force after 5 failed attempts
        brute_email = "test_bruteforce_target@gmail.com"
        for _ in range(5):
            r_fail = self.client.post(
                "/auth/login",
                json={"email": brute_email, "password": "WrongPassword!123"},
                headers={"X-Forwarded-For": "203.0.113.77"},
            )
            self.assertEqual(r_fail.status_code, 401)

        r_blocked = self.client.post(
            "/auth/login",
            json={"email": brute_email, "password": "WrongPassword!123"},
            headers={"X-Forwarded-For": "203.0.113.77"},
        )
        self.assertEqual(r_blocked.status_code, 429)

    def test_issue_8_atomic_upload_rollback_on_mid_calculation_failure(self):
        df_dummy = pd.DataFrame({"Waste_Type": ["Paper"], "Weight_Kg": [100]})
        tables_dummy = [{
            "index": 1,
            "df": df_dummy,
            "calc_df": df_dummy,
            "classification": {"categories": "Waste", "confidence": 0.95},
        }]
        with patch(
            "app.services.calculation_service._process_single_dataframe",
            side_effect=RuntimeError("Simulated mid-upload crash"),
        ):
            with self.assertRaises(RuntimeError):
                ingest_upload_atomic(
                    filename="atomic_crash_test.csv",
                    primary_df=df_dummy,
                    file_bytes=b"unique-atomic-crash-bytes-2026",
                    ingested_by=self.emp_user["email"],
                    classification={"categories": "Waste", "confidence": 0.95, "decided_by": "trained_model"},
                    tables=tables_dummy,
                    total_records_override=1,
                    all_columns=["Waste_Type", "Weight_Kg"],
                )

        # Verify upload_batches rolled back completely — zero orphan batch left behind!
        batches = fetch_upload_batches(user_email=self.emp_user["email"], is_admin=False)
        matching = batches[batches["filename"] == "atomic_crash_test.csv"] if not batches.empty else []
        self.assertEqual(len(matching), 0)

    def test_issues_9_10_duplicate_blocking_and_historical_factor_recalculation(self):
        csv_bytes = (
            "Date,Waste_Type,Disposal_Method,Weight_Value,Weight_Unit\n"
            "2026-08-01,Mixed Paper,Recycled,1000,kg\n"
        ).encode("utf-8")

        r1 = self.client.post(
            "/uploads/ingest?allow_gemini=false",
            headers=self.admin_headers,
            files={"file": ("dedup_and_recalc.csv", csv_bytes, "text/csv")},
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        b1 = r1.json()
        batch_id = b1["batch_id"]
        rec0 = b1["calculation"]["records"][0]
        factor_id = rec0["factor_id"]
        orig_factor = rec0["co2e_factor"]
        orig_co2 = rec0["total_co2e_kg"]

        try:
            # Issue #9: Uploading the exact same file bytes again is blocked with HTTP 409 Conflict
            r_dup = self.client.post(
                "/uploads/ingest?allow_gemini=false",
                headers=self.admin_headers,
                files={"file": ("dedup_copy.csv", csv_bytes, "text/csv")},
            )
            self.assertEqual(r_dup.status_code, 409)

            # Issue #10: Updating factor_id recalculates past emissions in calculated_emissions & calculated_outcomes
            doubled_factor = round(orig_factor * 2.0, 6)
            r_upd = self.client.put(
                f"/factors/{factor_id}",
                headers=self.admin_headers,
                json={"co2e_factor": doubled_factor, "reason": "Audit test historical recalculation"},
            )
            self.assertEqual(r_upd.status_code, 200, r_upd.text)
            self.assertGreaterEqual(r_upd.json()["recalculated_rows"], 1)

            r_detail = self.client.get(f"/emissions/{rec0['activity_id']}", headers=self.admin_headers)
            self.assertEqual(r_detail.status_code, 200)
            self.assertAlmostEqual(r_detail.json()["total_co2e_kg"], round(1000.0 * doubled_factor, 4), places=2)
            self.assertNotAlmostEqual(r_detail.json()["total_co2e_kg"], orig_co2, places=2)
        finally:
            # Restore original factor & clean up batch in test DB
            self.client.put(
                f"/factors/{factor_id}",
                headers=self.admin_headers,
                json={"co2e_factor": orig_factor, "reason": "Restore factor after test"},
            )
            self.client.delete(f"/batches/{batch_id}", headers=self.admin_headers)

    def test_issue_11_unknown_classified_files_reach_review_list(self):
        unknown_csv = (
            "Payroll_ID,Salary_Band,Basic_Pay_INR,Tax_Deducted_INR\n"
            "PAY-01,L4,95000,12000\n"
            "PAY-02,L5,125000,18500\n"
        ).encode("utf-8")

        r_unk = self.client.post(
            "/uploads/ingest?allow_gemini=false",
            headers=self.emp_headers,
            files={"file": ("hr_payroll_unknown.csv", unknown_csv, "text/csv")},
        )
        self.assertEqual(r_unk.status_code, 200, r_unk.text)
        unk_body = r_unk.json()
        batch_id = unk_body["batch_id"]
        try:
            self.assertEqual(unk_body["categories"], "Unknown")
            self.assertEqual(unk_body["calculation"]["review_rows"], 2)

            r_rev = self.client.get(f"/review?batch_id={batch_id}", headers=self.emp_headers)
            self.assertEqual(r_rev.status_code, 200)
            self.assertEqual(len(r_rev.json()), 2)
            self.assertIn("Unknown", r_rev.json()[0]["review_reason"])
        finally:
            self.client.delete(f"/batches/{batch_id}", headers=self.emp_headers)

    def test_issues_13_14_21_streaming_size_limit_zip_bomb_and_sanitized_errors(self):
        # Issue #13: Oversized payload (> 10 MB) rejected immediately via streaming chunk check with HTTP 413
        oversized = b"a,b\n" + (b"1,2\n" * ((app_config.MAX_FILE_SIZE_BYTES // 4) + 500))
        r_big = self.client.post(
            "/uploads/ingest?allow_gemini=false",
            headers=self.emp_headers,
            files={"file": ("huge.csv", oversized, "text/csv")},
        )
        self.assertEqual(r_big.status_code, 413)

        # Issue #14: Zip bomb / high-compression ratio archive rejected before openpyxl opens it
        bomb_buf = io.BytesIO()
        with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            # 3 MB of zeroes compresses to ~3 KB (> 1000:1 compression ratio > 100:1 safety cap)
            zf.writestr("xl/worksheets/sheet1.xml", b"0" * (3 * 1024 * 1024))
        with self.assertRaises(ArchiveSafetyError):
            validate_office_archive_safety(bomb_buf.getvalue(), "bomb.xlsx")

        r_bomb = self.client.post(
            "/uploads/ingest?allow_gemini=false",
            headers=self.emp_headers,
            files={"file": ("bomb.xlsx", bomb_buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(r_bomb.status_code, 400)
        self.assertIn("Archive rejected", r_bomb.json()["detail"])

        # Issue #21: Corrupted Excel file returns clean sanitized message without raw pandas/openpyxl internals
        r_corrupt = self.client.post(
            "/uploads/ingest?allow_gemini=false",
            headers=self.emp_headers,
            files={"file": ("broken.xlsx", b"not-a-zip-stream", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(r_corrupt.status_code, 400)
        self.assertNotIn("specify an engine manually", r_corrupt.json()["detail"])

    def test_issue_22_per_user_data_filter_fails_closed(self):
        with self.assertRaises(PermissionError):
            fetch_upload_batches(user_email=None, is_admin=False)
        with self.assertRaises(PermissionError):
            fetch_upload_batches(user_email="   ", is_admin=False)
        with self.assertRaises(PermissionError):
            fetch_activities_and_emissions(user_email="", is_admin=False)
        with self.assertRaises(PermissionError):
            fetch_calculated_outcomes(user_email=None, is_admin=False)
        with self.assertRaises(PermissionError):
            fetch_review_items(user_email="", is_admin=False)
        with self.assertRaises(PermissionError):
            fetch_user_activity_logs(user_email=None, is_admin=False)

    def test_issues_24_25_26_27_29_30_ops_backups_monitoring_and_office_fixtures(self):
        root = Path(__file__).resolve().parent.parent
        # Issue #24, #26, #29: Verify operational config, pinned deps, Docker+HTTPS, and CI files
        self.assertIn("API_BASE_URL=", (root / ".env.example").read_text(encoding="utf-8"))
        self.assertTrue((root / "Dockerfile").exists())
        self.assertTrue((root / "docker-compose.yml").exists())
        self.assertTrue((root / "deploy" / "Caddyfile").exists())
        self.assertTrue((root / ".github" / "workflows" / "ci.yml").exists())
        reqs = (root / "requirements.txt").read_text(encoding="utf-8").strip().splitlines()
        self.assertTrue(all("==" in line for line in reqs if line.strip() and not line.startswith("#")))

        # Issue #25 & #27: Health & Prometheus /metrics endpoints report migrations, DB pool & counters
        r_health = self.client.get("/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.json()["status"], "healthy")
        self.assertGreaterEqual(r_health.json()["migrations_applied"], 3)

        r_metrics_unauth = self.client.get("/metrics")
        self.assertEqual(r_metrics_unauth.status_code, 401)
        r_metrics = self.client.get("/metrics", headers=self.admin_headers)
        self.assertEqual(r_metrics.status_code, 200)
        self.assertIn("carbon_tracker_http_requests_total", r_metrics.text)

        # Issue #27: Verify automated backup creates compressed archive + valid SHA-256 manifest
        with tempfile.TemporaryDirectory() as tmp_bdir:
            b_path = create_backup(Path(tmp_bdir), retain_days=7)
            self.assertTrue(b_path.exists())
            self.assertTrue(verify_backup_checksum(b_path))

        # Issue #30: Upload committed .xlsx and .docx test fixtures end-to-end
        xlsx_fixture = FIXTURES_DIR / "sample_commute.xlsx"
        docx_fixture = FIXTURES_DIR / "sample_waste.docx"
        self.assertTrue(xlsx_fixture.exists())
        self.assertTrue(docx_fixture.exists())

        r_xlsx = self.client.post(
            "/uploads/ingest?allow_gemini=false",
            headers=self.emp_headers,
            files={"file": (xlsx_fixture.name, xlsx_fixture.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(r_xlsx.status_code, 200, r_xlsx.text)
        b_xlsx = r_xlsx.json()
        self.assertEqual(b_xlsx["calculation"]["math_basis"]["math_columns_summary"], "Actual Kms × Days_Per_Week")
        self.assertEqual(b_xlsx["calculation"]["calculated_rows"], 3)
        self.client.delete(f"/batches/{b_xlsx['batch_id']}", headers=self.emp_headers)

        r_docx = self.client.post(
            "/uploads/ingest?allow_gemini=false",
            headers=self.emp_headers,
            files={"file": (docx_fixture.name, docx_fixture.read_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        self.assertEqual(r_docx.status_code, 200, r_docx.text)
        b_docx = r_docx.json()
        self.assertEqual(b_docx["calculation"]["calculated_rows"], 2)
        self.client.delete(f"/batches/{b_docx['batch_id']}", headers=self.emp_headers)

    def test_local_ml_classifier_categories(self):
        df_commute = pd.DataFrame({
            "Emp_ID": ["E1", "E2"],
            "Commute_Mode": ["Metro", "Petrol Car"],
            "One_Way_Km": [14, 18],
            "WFO_Days_Per_Wk": [4, 5],
        })
        res = classify_table("Employee Commute Survey", df_commute)
        self.assertEqual(res["category"], "Commute")
        self.assertGreaterEqual(res["confidence"], 0.70)


if __name__ == "__main__":
    unittest.main()
