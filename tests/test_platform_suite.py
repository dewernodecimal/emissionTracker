"""Week 6 Unit & Integration Test Suite for the Scope 3 ESG Carbon Platform.

Covers:
1. Deterministic unit conversion & edge cases (`app/services/unit_converter.py`)
2. Fuzzy column mapping, Actual-vs-Planned priority & wide-table unpivoting (`app/services/column_mapper.py`)
3. Local Scope 3 ML classification (`app/services/classifier_service.py`)
4. End-to-end JWT API ingestion, `standardized_activities`, `calculated_outcomes`,
   `user_activity_logs`, and Week 7 user error handling (`app/api.py`)
"""
import unittest
import pandas as pd
from dotenv import load_dotenv

load_dotenv(".env")

from fastapi.testclient import TestClient
from app.api import app as fastapi_app
from app.database import get_connection
from app.init_db import init_database
from app.ml.scope3_classifier import classify_table
from app.services.auth_service import create_access_token, ensure_default_admin
from app.services.column_mapper import (
    extract_unit_hint_from_header,
    map_columns,
    unpivot_wide_monthly_table,
)
from app.services.unit_converter import (
    clean_and_convert_unit,
    clean_date,
    convert_unit_with_meta,
)


class TestUnitConverter(unittest.TestCase):
    """Test deterministic unit conversions and edge cases."""

    def test_distance_conversions(self):
        val, std_u, orig_u, err = convert_unit_with_meta(100, "miles", "", "Travel")
        self.assertIsNone(err)
        self.assertEqual(orig_u, "miles")
        self.assertEqual(std_u, "km")
        self.assertAlmostEqual(val, 160.9344, places=3)

        val_nmi, std_u, orig_u, err = convert_unit_with_meta(10, "nmi", "", "Travel")
        self.assertIsNone(err)
        self.assertEqual(std_u, "km")
        self.assertAlmostEqual(val_nmi, 18.52, places=3)

        val_yd, std_u, _, err = convert_unit_with_meta(1000, "yards", "", "Commute")
        self.assertIsNone(err)
        self.assertAlmostEqual(val_yd, 0.9144, places=4)

        val_ft, std_u, _, err = convert_unit_with_meta(1000, "feet", "", "Commute")
        self.assertIsNone(err)
        self.assertAlmostEqual(val_ft, 0.3048, places=4)

    def test_weight_conversions(self):
        val_t, std_u, orig_u, err = convert_unit_with_meta("2.5 tonnes", "", "", "Waste")
        self.assertIsNone(err)
        self.assertEqual(orig_u, "tonnes")
        self.assertEqual(std_u, "kg")
        self.assertAlmostEqual(val_t, 2500.0, places=2)

        val_lb, std_u, orig_u, err = convert_unit_with_meta(10, "lbs", "", "Waste")
        self.assertIsNone(err)
        self.assertEqual(orig_u, "lbs")
        self.assertEqual(std_u, "kg")
        self.assertAlmostEqual(val_lb, 4.5359, places=3)

        val_q, _, orig_u, err = convert_unit_with_meta(3, "quintals", "", "Waste")
        self.assertIsNone(err)
        self.assertEqual(orig_u, "quintals")
        self.assertAlmostEqual(val_q, 300.0, places=2)

        val_st, _, _, err = convert_unit_with_meta(1, "short ton", "", "Waste")
        self.assertIsNone(err)
        self.assertAlmostEqual(val_st, 907.1847, places=3)

        val_lt, _, _, err = convert_unit_with_meta(1, "long ton", "", "Waste")
        self.assertIsNone(err)
        self.assertAlmostEqual(val_lt, 1016.0469, places=3)

    def test_slabs_parentheticals_and_lodging(self):
        val_slab, std_u, orig_u, err = convert_unit_with_meta("15-20 km", "", "", "Commute")
        self.assertIsNone(err)
        self.assertEqual(val_slab, 17.5)
        self.assertEqual(std_u, "km")
        self.assertEqual(orig_u, "km")

        val_mt, std_u, orig_u, err = convert_unit_with_meta(4, "metric tonnes (MT)", "", "Waste")
        self.assertIsNone(err)
        self.assertEqual(val_mt, 4000.0)
        self.assertEqual(std_u, "kg")

        val_h, std_u, orig_u, err = convert_unit_with_meta(3, "nights", "", "Travel")
        self.assertIsNone(err)
        self.assertEqual(val_h, 3.0)
        self.assertEqual(std_u, "room-night")

    def test_invalid_and_edge_inputs(self):
        val, std_u, err = clean_and_convert_unit(None, "km", "", "Travel")
        self.assertIsNone(val)
        self.assertIn("Missing", err)

        val, std_u, err = clean_and_convert_unit(-25, "km", "", "Travel")
        self.assertIsNone(val)
        self.assertIn("Negative", err)

        val, std_u, orig_u, err = convert_unit_with_meta(15, "gallons", "", "Travel")
        self.assertIsNone(val)
        self.assertEqual(orig_u, "gallons")
        self.assertIn("Unrecognized unit", err)

    def test_date_cleaning(self):
        self.assertEqual(clean_date("2026-07-14"), "2026-07-14")
        self.assertEqual(clean_date("14/07/2026"), "2026-07-14")
        self.assertIsNone(clean_date("not-a-date"))


class TestColumnMapper(unittest.TestCase):
    """Test deterministic column mapping, Actual-vs-Planned tie-breaking, and wide-table unpivoting."""

    def test_actual_kms_supersedes_planned_kms(self):
        df = pd.DataFrame({
            "Trip Sheet No": ["TS1", "TS2"],
            "Trip Kind": ["Logout drop", "Login pickup"],
            "Planned Kms": [12.0, 15.0],
            "Actual Kms": [18.5, 19.2],
            "Bill Amount": [450, 520],
        })
        res = map_columns(df, "Commute")
        self.assertEqual(res["mapping"]["activity_value"], "Actual Kms")
        self.assertEqual(res["mapping"]["activity_type"], "Trip Kind")
        self.assertEqual(res["header_unit_hint"], "km")

    def test_money_columns_never_mapped_as_quantity(self):
        df = pd.DataFrame({
            "Employee": ["Aarav"],
            "Travel Mode": ["Flight"],
            "Transaction Amount": [14500],
            "Ticket Fare": [14200],
        })
        res = map_columns(df, "Travel")
        self.assertIsNone(res["mapping"]["activity_value"])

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
        self.assertEqual(len(melted), 6)  # 2 real streams x 3 months (Total row & Total col dropped)
        self.assertIn("Quantity (kg)", melted.columns)

    def test_header_unit_extraction(self):
        self.assertEqual(extract_unit_hint_from_header("Distance (miles)"), "miles")
        self.assertEqual(extract_unit_hint_from_header("Net Weight (Tonnes)"), "tonnes")
        self.assertEqual(extract_unit_hint_from_header("No. of Nights"), "room-night")


class TestClassifierAndEndToEndAPI(unittest.TestCase):
    """Test ML classifier, JWT security, Week 7 error handling, calculated_outcomes, and user_activity_logs."""

    @classmethod
    def setUpClass(cls):
        init_database()
        ensure_default_admin()
        cls.client = TestClient(fastapi_app)
        conn = get_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, full_name, email, department, role FROM users ORDER BY user_id ASC LIMIT 1;")
            u = cur.fetchone()
        conn.close()
        cls.user_email = u[2]
        cls.token = create_access_token({
            "user_id": u[0],
            "full_name": u[1],
            "email": u[2],
            "department": u[3],
            "role": u[4],
        })
        cls.headers = {"Authorization": f"Bearer {cls.token}"}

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

        df_waste = pd.DataFrame({
            "Facility": ["Plant A", "Plant B"],
            "Waste_Stream": ["Cardboard", "Food Waste"],
            "Disposal_Method": ["Recycled", "Composted"],
            "Weight_Kg": [420, 180],
        })
        res_w = classify_table("Monthly Waste Log", df_waste)
        self.assertEqual(res_w["category"], "Waste")
        self.assertGreaterEqual(res_w["confidence"], 0.70)

    def test_jwt_authentication_required(self):
        resp_no_token = self.client.get("/dashboard/kpis")
        self.assertIn(resp_no_token.status_code, (401, 403))

        resp_bad_token = self.client.get(
            "/dashboard/kpis",
            headers={"Authorization": "Bearer invalid.jwt.token"},
        )
        self.assertEqual(resp_bad_token.status_code, 401)

    def test_week7_upload_error_handling(self):
        # 1. Unsupported extension (.pdf)
        r_ext = self.client.post(
            "/uploads/ingest",
            headers=self.headers,
            files={"file": ("invoice.pdf", b"%PDF-1.4 fake bytes", "application/pdf")},
        )
        self.assertEqual(r_ext.status_code, 400)
        self.assertIn("Unsupported file format", r_ext.json()["detail"])

        # 2. Empty 0-byte file
        r_empty = self.client.post(
            "/uploads/ingest",
            headers=self.headers,
            files={"file": ("empty.csv", b"", "text/csv")},
        )
        self.assertEqual(r_empty.status_code, 400)
        self.assertIn("empty", r_empty.json()["detail"].lower())

        # 3. Corrupted .xlsx archive
        r_corrupt = self.client.post(
            "/uploads/ingest",
            headers=self.headers,
            files={"file": ("broken.xlsx", b"not-a-valid-zip-archive", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(r_corrupt.status_code, 400)
        self.assertIn("Could not", r_corrupt.json()["detail"])

    def test_ingest_populates_standardized_outcomes_and_logs_then_deletes(self):
        csv_bytes = (
            "Date,Employee,Waste_Type,Disposal_Method,Weight_Value,Weight_Unit\n"
            "2026-08-01,OpsTeam,Mixed Paper,Recycled,2,tonnes\n"
            "2026-08-02,OpsTeam,Food Waste,Composted,500,kg\n"
        ).encode("utf-8")

        r_ing = self.client.post(
            "/uploads/ingest",
            headers=self.headers,
            files={"file": ("unit_test_waste.csv", csv_bytes, "text/csv")},
        )
        self.assertEqual(r_ing.status_code, 200, r_ing.text)
        body = r_ing.json()
        batch_id = body["batch_id"]
        try:
            calc = body["calculation"]
            self.assertEqual(calc["calculated_rows"], 2)
            self.assertEqual(calc["math_basis"]["math_columns_summary"], "Weight_Value")
            self.assertEqual(calc["records"][0]["original_unit"], "tonnes")
            self.assertEqual(calc["records"][0]["standard_unit"], "kg")
            self.assertIsInstance(calc["records"][0]["sent_to_gemini"], bool)

            # Verify calculated_outcomes endpoint returns flattened UI-ready rows
            r_out = self.client.get(f"/emissions/outcomes?batch_id={batch_id}", headers=self.headers)
            self.assertEqual(r_out.status_code, 200)
            outcomes = r_out.json()
            self.assertEqual(len(outcomes), 2)
            self.assertEqual(outcomes[0]["original_unit"], "tonnes")
            self.assertEqual(outcomes[0]["standard_unit"], "kg")

            # Verify UI event logging endpoint
            r_ev = self.client.post(
                "/logs/event",
                headers=self.headers,
                json={
                    "action_type": "EXPORT_DOCX",
                    "target_entity": "report",
                    "target_id": str(batch_id),
                    "details": "Unit test DOCX export check",
                },
            )
            self.assertEqual(r_ev.status_code, 200)
            self.assertTrue(r_ev.json()["logged"])
        finally:
            # Delete batch & verify DELETE_BATCH is logged in user_activity_logs
            r_del = self.client.delete(f"/batches/{batch_id}", headers=self.headers)
            self.assertEqual(r_del.status_code, 200)

        r_logs = self.client.get("/logs?limit=20", headers=self.headers)
        self.assertEqual(r_logs.status_code, 200)
        actions_logged = [entry["action_type"] for entry in r_logs.json()]
        self.assertIn("UPLOAD_FILE", actions_logged)
        self.assertIn("DELETE_BATCH", actions_logged)

    def test_user_activity_logs_edge_cases(self):
        # 1. Failed login attempt logs LOGIN_FAILED with status='FAILED'
        r_bad_login = self.client.post(
            "/auth/login",
            json={"email": self.user_email, "password": "wrongpassword_edge_case"},
        )
        self.assertEqual(r_bad_login.status_code, 401)

        # 2. Failed delete on missing batch logs DELETE_BATCH_FAILED with status='FAILED'
        r_bad_del = self.client.delete("/batches/99999999", headers=self.headers)
        self.assertEqual(r_bad_del.status_code, 404)

        # 3. Query logs filtered by status='FAILED'
        r_failed_logs = self.client.get("/logs?status=FAILED&limit=30", headers=self.headers)
        self.assertEqual(r_failed_logs.status_code, 200)
        failed_entries = r_failed_logs.json()
        failed_actions = [e["action_type"] for e in failed_entries]
        self.assertIn("LOGIN_FAILED", failed_actions)
        self.assertIn("DELETE_BATCH_FAILED", failed_actions)
        self.assertTrue(all(e["status"] == "FAILED" for e in failed_entries))


if __name__ == "__main__":
    unittest.main()
