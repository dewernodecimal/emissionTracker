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
    """Read calculated rows directly from the flattened UI-ready calculated_outcomes table (scoped per user if Employee)."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            base_query = """
                SELECT co.outcome_id, co.activity_id, co.batch_id, co.filename,
                       co.scope_category AS detected_category, co.raw_activity,
                       co.activity_type, co.original_unit, co.standard_value, co.standard_unit,
                       co.math_column, co.factor_used, co.calculation_formula, co.sent_to_gemini,
                       co.date_occurred, co.department, co.employee_or_entity,
                       co.status, co.factor_id, co.co2e_factor, co.factor_unit,
                       co.total_co2e_kg, co.total_co2e_tonnes, co.created_at AS calculated_at,
                       sa.confidence_score, sa.raw_payload
                FROM calculated_outcomes co
                LEFT JOIN standardized_activities sa ON co.activity_id = sa.activity_id
                WHERE co.status = 'calculated'
            """
            if not is_admin and user_email:
                cur.execute(
                    base_query + " AND co.ingested_by_user = %s ORDER BY co.activity_id DESC;",
                    (user_email,),
                )
            else:
                cur.execute(base_query + " ORDER BY co.activity_id DESC;")
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_calculated_outcomes(
    user_email: str = None,
    is_admin: bool = True,
    batch_id: int = None,
    only_calculated: bool = False,
    limit: int = 2000,
) -> pd.DataFrame:
    """Fetch rows directly from the flattened calculated_outcomes table (including both calculated and uncalculated rows)."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT outcome_id, activity_id, batch_id, filename, ingested_by_user,
                       scope_category, status, raw_activity, activity_type, math_column,
                       original_unit, standard_value, standard_unit, factor_id, co2e_factor,
                       factor_unit, factor_used, calculation_formula, total_co2e_kg,
                       total_co2e_tonnes, sent_to_gemini, uncalculated_reason,
                       date_occurred, department, employee_or_entity, created_at
                FROM calculated_outcomes
                WHERE 1=1
            """
            params = []
            if not is_admin and user_email:
                query += " AND ingested_by_user = %s"
                params.append(user_email)
            if batch_id is not None:
                query += " AND batch_id = %s"
                params.append(int(batch_id))
            if only_calculated:
                query += " AND status = 'calculated'"
            query += " ORDER BY activity_id ASC LIMIT %s;"
            params.append(int(limit))
            cur.execute(query, tuple(params))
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


def ensure_user_activity_logs_table():
    """Ensure user_activity_logs exists (including status & source columns) before writing or querying audit events."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS user_activity_logs (
                    log_id SERIAL PRIMARY KEY,
                    user_email TEXT NOT NULL,
                    user_role TEXT,
                    action_type TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'SUCCESS',
                    source TEXT NOT NULL DEFAULT 'API',
                    target_entity TEXT,
                    target_id TEXT,
                    details TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cur.execute("ALTER TABLE user_activity_logs ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'SUCCESS';")
            cur.execute("ALTER TABLE user_activity_logs ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'API';")
        conn.commit()
    finally:
        conn.close()


def log_user_activity(
    user_email: str,
    action_type: str,
    user_role: str = None,
    target_entity: str = None,
    target_id: str = None,
    details: str = None,
    status: str = "SUCCESS",
    source: str = "API",
) -> int | None:
    """Record any user action or failure (LOGIN, SIGNUP, UPLOAD, UPDATE, DELETE, EXPORT, DENIED) in user_activity_logs."""
    if not action_type:
        return None
    safe_email = str(user_email).strip()[:200] if user_email and str(user_email).strip() else "anonymous"
    safe_status = str(status).strip().upper()[:32] if status else "SUCCESS"
    safe_source = str(source).strip().upper()[:16] if source else "API"
    ensure_user_activity_logs_table()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO user_activity_logs
                    (user_email, user_role, action_type, status, source, target_entity, target_id, details)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING log_id;
                """,
                (
                    safe_email,
                    str(user_role).strip()[:32] if user_role else None,
                    str(action_type).strip().upper()[:64],
                    safe_status,
                    safe_source,
                    str(target_entity).strip()[:64] if target_entity else None,
                    str(target_id).strip()[:128] if target_id is not None else None,
                    str(details).strip()[:1000] if details else None,
                ),
            )
            log_id = cur.fetchone()[0]
        conn.commit()
        return int(log_id)
    except Exception:
        return None
    finally:
        conn.close()


def fetch_user_activity_logs(user_email: str = None, is_admin: bool = True, limit: int = 300) -> pd.DataFrame:
    """Fetch user_activity_logs (all users for Admin, or own actions for Employee)."""
    ensure_user_activity_logs_table()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if not is_admin and user_email:
                cur.execute(
                    """
                    SELECT log_id, user_email, user_role, action_type, status, source,
                           target_entity, target_id, details, created_at
                    FROM user_activity_logs
                    WHERE user_email = %s
                    ORDER BY created_at DESC, log_id DESC
                    LIMIT %s;
                    """,
                    (user_email, int(limit)),
                )
            else:
                cur.execute(
                    """
                    SELECT log_id, user_email, user_role, action_type, status, source,
                           target_entity, target_id, details, created_at
                    FROM user_activity_logs
                    ORDER BY created_at DESC, log_id DESC
                    LIMIT %s;
                    """,
                    (int(limit),),
                )
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()
