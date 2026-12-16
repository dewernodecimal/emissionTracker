import hashlib
import json
import pandas as pd
from app.database import get_connection


def log_upload_batch(
    filename: str,
    df: pd.DataFrame,
    file_bytes: bytes,
    ingested_by: str,
    detected_category: str = None,
    confidence_score: float = None,
    decided_by: str = None,
    total_records_override: int = None,
    all_columns: list = None,
):
    """Insert a new uploaded file record (with category & confidence) in PostgreSQL upload_batches."""
    file_hash = hashlib.sha256(file_bytes).hexdigest()
    total_rows = int(total_records_override) if total_records_override is not None else int(df.shape[0])
    cols_to_save = all_columns if all_columns is not None else df.columns.tolist()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO upload_batches
                    (filename, total_records, file_size_bytes, file_hash_sha256,
                     raw_columns, ingested_by_user, detected_category, confidence_score, decided_by)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
                RETURNING batch_id;
                """,
                (
                    filename,
                    total_rows,
                    len(file_bytes),
                    file_hash,
                    json.dumps(cols_to_save),
                    ingested_by,
                    detected_category,
                    float(confidence_score) if confidence_score is not None else None,
                    decided_by,
                ),
            )
            batch_id = cur.fetchone()[0]
        conn.commit()
        return batch_id
    finally:
        conn.close()


def fetch_upload_batches(user_email: str = None, is_admin: bool = True) -> pd.DataFrame:
    """Fetch upload_batches (all rows for Admin, or scoped to ingested_by_user for Employees)."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if not is_admin and user_email:
                cur.execute(
                    """
                    SELECT batch_id, filename, upload_timestamp, total_records,
                           file_size_bytes, file_hash_sha256, raw_columns, ingested_by_user,
                           detected_category, confidence_score, decided_by
                    FROM upload_batches
                    WHERE ingested_by_user = %s
                    ORDER BY upload_timestamp DESC;
                    """,
                    (user_email,),
                )
            else:
                cur.execute(
                    """
                    SELECT batch_id, filename, upload_timestamp, total_records,
                           file_size_bytes, file_hash_sha256, raw_columns, ingested_by_user,
                           detected_category, confidence_score, decided_by
                    FROM upload_batches
                    ORDER BY upload_timestamp DESC;
                    """
                )
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_emission_factors() -> pd.DataFrame:
    """Fetch all emission_factors joined with data_sources."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ef.factor_id, ds.source_name, ds.version_year, ds.url,
                       ef.scope_category, ef.category_name, ef.activity_type,
                       ef.unit, ef.co2e_factor
                FROM emission_factors ef
                JOIN data_sources ds ON ef.source_id = ds.id
                ORDER BY ef.scope_category, ef.activity_type;
                """
            )
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_activities_and_emissions(user_email: str = None, is_admin: bool = True) -> pd.DataFrame:
    """Fetch calculated standardized_activities joined with calculated_emissions (scoped per user if Employee)."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if not is_admin and user_email:
                cur.execute(
                    """
                    SELECT sa.activity_id, sa.batch_id, sa.detected_category,
                           sa.activity_type, sa.standard_value, sa.standard_unit,
                           sa.math_column, sa.calculation_formula, sa.sent_to_gemini,
                           sa.date_occurred, sa.department, sa.employee_or_entity,
                           sa.confidence_score, sa.status, sa.raw_payload,
                           ce.factor_id, ef.co2e_factor, ef.unit AS factor_unit,
                           ce.total_co2e_kg, ce.total_co2e_tonnes, ce.calculated_at
                    FROM standardized_activities sa
                    JOIN upload_batches ub ON sa.batch_id = ub.batch_id
                    JOIN calculated_emissions ce ON sa.activity_id = ce.activity_id
                    JOIN emission_factors ef ON ce.factor_id = ef.factor_id
                    WHERE sa.status = 'calculated' AND ub.ingested_by_user = %s
                    ORDER BY sa.activity_id DESC;
                    """,
                    (user_email,),
                )
            else:
                cur.execute(
                    """
                    SELECT sa.activity_id, sa.batch_id, sa.detected_category,
                           sa.activity_type, sa.standard_value, sa.standard_unit,
                           sa.math_column, sa.calculation_formula, sa.sent_to_gemini,
                           sa.date_occurred, sa.department, sa.employee_or_entity,
                           sa.confidence_score, sa.status, sa.raw_payload,
                           ce.factor_id, ef.co2e_factor, ef.unit AS factor_unit,
                           ce.total_co2e_kg, ce.total_co2e_tonnes, ce.calculated_at
                    FROM standardized_activities sa
                    JOIN calculated_emissions ce ON sa.activity_id = ce.activity_id
                    JOIN emission_factors ef ON ce.factor_id = ef.factor_id
                    WHERE sa.status = 'calculated'
                    ORDER BY sa.activity_id DESC;
                    """
                )
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_review_items(user_email: str = None, is_admin: bool = True) -> pd.DataFrame:
    """Fetch rows routed to the Review List (all rows for Admin, or scoped per user for Employees)."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if not is_admin and user_email:
                cur.execute(
                    """
                    SELECT sa.activity_id, sa.batch_id, ub.filename, sa.detected_category,
                           sa.activity_type, sa.standard_value, sa.standard_unit,
                           sa.math_column, sa.calculation_formula, sa.sent_to_gemini,
                           sa.review_reason, sa.date_occurred, sa.department,
                           sa.employee_or_entity, sa.raw_payload
                    FROM standardized_activities sa
                    JOIN upload_batches ub ON sa.batch_id = ub.batch_id
                    WHERE sa.status = 'needs_review' AND ub.ingested_by_user = %s
                    ORDER BY sa.activity_id DESC;
                    """,
                    (user_email,),
                )
            else:
                cur.execute(
                    """
                    SELECT sa.activity_id, sa.batch_id, ub.filename, sa.detected_category,
                           sa.activity_type, sa.standard_value, sa.standard_unit,
                           sa.math_column, sa.calculation_formula, sa.sent_to_gemini,
                           sa.review_reason, sa.date_occurred, sa.department,
                           sa.employee_or_entity, sa.raw_payload
                    FROM standardized_activities sa
                    JOIN upload_batches ub ON sa.batch_id = ub.batch_id
                    WHERE sa.status = 'needs_review'
                    ORDER BY sa.activity_id DESC;
                    """
                )
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def ensure_factor_logs_table():
    """Create factor_change_logs table if it does not exist yet."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS factor_change_logs (
                    log_id SERIAL PRIMARY KEY,
                    factor_id INTEGER NOT NULL REFERENCES emission_factors(factor_id),
                    activity_type TEXT NOT NULL,
                    old_factor NUMERIC(12, 6) NOT NULL,
                    new_factor NUMERIC(12, 6) NOT NULL,
                    changed_by TEXT NOT NULL,
                    reason TEXT,
                    changed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
        conn.commit()
    finally:
        conn.close()


def update_emission_factor(factor_id: int, new_factor: float, changed_by: str, reason: str = ""):
    """Update an emission factor and log the change in factor_change_logs."""
    ensure_factor_logs_table()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT activity_type, co2e_factor FROM emission_factors WHERE factor_id = %s;",
                (factor_id,),
            )
            row = cur.fetchone()
            if not row:
                raise ValueError(f"Factor ID {factor_id} not found.")
            activity_type, old_factor = row

            cur.execute(
                "UPDATE emission_factors SET co2e_factor = %s WHERE factor_id = %s;",
                (new_factor, factor_id),
            )
            cur.execute(
                """
                INSERT INTO factor_change_logs
                    (factor_id, activity_type, old_factor, new_factor, changed_by, reason)
                VALUES (%s, %s, %s, %s, %s, %s);
                """,
                (factor_id, activity_type, old_factor, new_factor, changed_by, reason.strip() or None),
            )
        conn.commit()
    finally:
        conn.close()


def fetch_factor_change_logs() -> pd.DataFrame:
    """Fetch all rows from factor_change_logs."""
    ensure_factor_logs_table()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT log_id, factor_id, activity_type, old_factor, new_factor,
                       changed_by, reason, changed_at
                FROM factor_change_logs
                ORDER BY changed_at DESC;
                """
            )
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()
