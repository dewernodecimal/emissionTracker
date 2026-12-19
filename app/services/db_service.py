"""PostgreSQL Data Access Service (Connection-Pooled, Fail-Closed Per-User Scope & SQL Pushdown)."""
import hashlib
import json
import pandas as pd
from app.database import get_connection
from app.logger import get_logger, increment_metric

_log = get_logger("db_service")


def _require_user_scope(user_email: str | None, is_admin: bool) -> str | None:
    """Fail-closed per-user filter: non-admin callers MUST supply a non-empty user_email."""
    if is_admin is True:
        return None
    clean_email = (user_email or "").strip().lower()
    if not clean_email:
        raise PermissionError("User email is required for non-admin data queries (fail-closed).")
    return clean_email


def find_duplicate_batch_by_hash(file_hash: str, user_email: str = None, cur=None) -> dict | None:
    """Check if an identical file (by SHA-256) was already uploaded by this user to prevent double-counting
    without leaking or blocking other users' uploads.
    """
    if not file_hash:
        return None
    norm_user = (user_email or "").strip().lower() or None

    def _query(cursor):
        if norm_user:
            cursor.execute(
                """
                SELECT batch_id, filename, upload_timestamp, ingested_by_user, detected_category
                FROM upload_batches
                WHERE file_hash_sha256 = %s AND LOWER(ingested_by_user) = %s
                ORDER BY batch_id DESC
                LIMIT 1;
                """,
                (file_hash, norm_user),
            )
        else:
            cursor.execute(
                """
                SELECT batch_id, filename, upload_timestamp, ingested_by_user, detected_category
                FROM upload_batches
                WHERE file_hash_sha256 = %s
                ORDER BY batch_id DESC
                LIMIT 1;
                """,
                (file_hash,),
            )
        row = cursor.fetchone()
        if not row:
            return None
        return {
            "batch_id": int(row[0]),
            "filename": row[1],
            "upload_timestamp": row[2].isoformat() if hasattr(row[2], "isoformat") else str(row[2]),
            "ingested_by_user": row[3],
            "detected_category": row[4],
        }

    if cur is not None:
        return _query(cur)

    conn = get_connection()
    try:
        with conn.cursor() as c:
            return _query(c)
    finally:
        conn.close()


def insert_upload_batch_in_tx(
    cur,
    filename: str,
    df: pd.DataFrame,
    file_bytes: bytes,
    ingested_by: str,
    detected_category: str = None,
    confidence_score: float = None,
    decided_by: str = None,
    total_records_override: int = None,
    all_columns: list = None,
    file_hash_override: str = None,
) -> int:
    """Insert upload_batches row inside caller's open transaction (for atomic all-or-nothing ingest)."""
    file_hash = file_hash_override or hashlib.sha256(file_bytes).hexdigest()
    total_rows = int(total_records_override) if total_records_override is not None else int(df.shape[0])
    cols_to_save = all_columns if all_columns is not None else df.columns.tolist()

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
            (ingested_by or "").strip().lower() or None,
            detected_category,
            float(confidence_score) if confidence_score is not None else None,
            decided_by,
        ),
    )
    return int(cur.fetchone()[0])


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
) -> int:
    """Standalone helper wrapping insert_upload_batch_in_tx in a committed transaction."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            batch_id = insert_upload_batch_in_tx(
                cur=cur,
                filename=filename,
                df=df,
                file_bytes=file_bytes,
                ingested_by=ingested_by,
                detected_category=detected_category,
                confidence_score=confidence_score,
                decided_by=decided_by,
                total_records_override=total_records_override,
                all_columns=all_columns,
            )
        conn.commit()
        return batch_id
    finally:
        conn.close()


def fetch_upload_batches(
    user_email: str = None,
    is_admin: bool = False,
    category: str = None,
    limit: int = 100,
    offset: int = 0,
) -> pd.DataFrame:
    """Fetch upload_batches with SQL WHERE + LIMIT/OFFSET pushdown (fail-closed per-user filter)."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT batch_id, filename, upload_timestamp, total_records,
                       file_size_bytes, file_hash_sha256, raw_columns, ingested_by_user,
                       detected_category, confidence_score, decided_by
                FROM upload_batches
                WHERE 1=1
            """
            params: list = []
            if scoped_email is not None:
                query += " AND LOWER(ingested_by_user) = %s"
                params.append(scoped_email)
            if category and category.strip():
                query += " AND detected_category ILIKE %s"
                params.append(f"%{category.strip()}%")
            query += " ORDER BY upload_timestamp DESC, batch_id DESC LIMIT %s OFFSET %s;"
            params.extend([int(limit), int(offset)])
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_batch_by_id(batch_id: int, user_email: str = None, is_admin: bool = False) -> dict | None:
    """Fetch a single upload batch directly by primary key in SQL (never loading all batches)."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT batch_id, filename, upload_timestamp, total_records,
                       file_size_bytes, file_hash_sha256, raw_columns, ingested_by_user,
                       detected_category, confidence_score, decided_by
                FROM upload_batches
                WHERE batch_id = %s
            """
            params: list = [int(batch_id)]
            if scoped_email is not None:
                query += " AND LOWER(ingested_by_user) = %s"
                params.append(scoped_email)
            cur.execute(query, tuple(params))
            row = cur.fetchone()
            if not row:
                return None
            cols = [desc[0] for desc in cur.description]
        return dict(zip(cols, row))
    finally:
        conn.close()


def fetch_emission_factors(scope_category: int = None) -> pd.DataFrame:
    """Fetch emission_factors joined with data_sources (with optional SQL category filter)."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT ef.factor_id, ds.source_name, ds.version_year, ds.url,
                       ef.scope_category, ef.category_name, ef.activity_type,
                       ef.unit, ef.co2e_factor
                FROM emission_factors ef
                JOIN data_sources ds ON ef.source_id = ds.id
            """
            params: list = []
            if scope_category is not None:
                query += " WHERE ef.scope_category = %s"
                params.append(int(scope_category))
            query += " ORDER BY ef.scope_category, ef.activity_type;"
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_activities_and_emissions(
    user_email: str = None,
    is_admin: bool = False,
    scope_category: int = None,
    batch_id: int = None,
    activity_type: str = None,
    limit: int = 200,
    offset: int = 0,
) -> pd.DataFrame:
    """Fetch calculated rows from calculated_outcomes with SQL WHERE + LIMIT/OFFSET pushdown."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT co.outcome_id, co.activity_id, co.batch_id, co.filename,
                       co.scope_category AS detected_category, co.raw_activity,
                       co.activity_type, co.original_unit, co.standard_value, co.standard_unit,
                       co.math_column, co.factor_used, co.calculation_formula, co.sent_to_gemini,
                       co.date_occurred, co.department, co.employee_or_entity,
                       co.status, co.factor_id, co.co2e_factor, co.factor_unit,
                       co.total_co2e_kg, co.total_co2e_tonnes, co.created_at AS calculated_at
                FROM calculated_outcomes co
                WHERE co.status = 'calculated'
            """
            params: list = []
            if scoped_email is not None:
                query += " AND LOWER(co.ingested_by_user) = %s"
                params.append(scoped_email)
            if scope_category is not None:
                query += " AND co.scope_category = %s"
                params.append(int(scope_category))
            if batch_id is not None:
                query += " AND co.batch_id = %s"
                params.append(int(batch_id))
            if activity_type and activity_type.strip():
                query += " AND LOWER(co.activity_type) = %s"
                params.append(activity_type.strip().lower())
            query += " ORDER BY co.activity_id DESC LIMIT %s OFFSET %s;"
            params.extend([int(limit), int(offset)])
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_emission_by_id(activity_id: int, user_email: str = None, is_admin: bool = False) -> dict | None:
    """Fetch a single calculated emission record (including raw_payload) directly by activity_id in SQL."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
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
                WHERE co.activity_id = %s AND co.status = 'calculated'
            """
            params: list = [int(activity_id)]
            if scoped_email is not None:
                query += " AND LOWER(co.ingested_by_user) = %s"
                params.append(scoped_email)
            cur.execute(query, tuple(params))
            row = cur.fetchone()
            if not row:
                return None
            cols = [desc[0] for desc in cur.description]
        return dict(zip(cols, row))
    finally:
        conn.close()


def fetch_emissions_summary_sql(user_email: str = None, is_admin: bool = False) -> dict:
    """Aggregate calculated CO2e totals directly in PostgreSQL via GROUP BY."""
    scoped_email = _require_user_scope(user_email, is_admin)
    scope_labels = {
        5: "Category 5: Waste Generated in Operations",
        6: "Category 6: Business Travel",
        7: "Category 7: Employee Commuting",
    }
    where_clause = "WHERE status = 'calculated'"
    params: list = []
    if scoped_email is not None:
        where_clause += " AND LOWER(ingested_by_user) = %s"
        params.append(scoped_email)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT COUNT(*), COALESCE(SUM(total_co2e_kg), 0) FROM calculated_outcomes {where_clause};",
                tuple(params),
            )
            total_records, total_kg_raw = cur.fetchone()
            total_kg = round(float(total_kg_raw or 0.0), 4)

            cur.execute(
                f"""
                SELECT scope_category, COUNT(*), COALESCE(SUM(total_co2e_kg), 0)
                FROM calculated_outcomes
                {where_clause} AND scope_category IS NOT NULL
                GROUP BY scope_category
                ORDER BY scope_category;
                """,
                tuple(params),
            )
            by_cat = [
                {
                    "scope_category": int(r[0]),
                    "label": scope_labels.get(int(r[0]), f"Category {r[0]}"),
                    "activity_count": int(r[1]),
                    "total_co2e_kg": round(float(r[2]), 4),
                    "total_co2e_tonnes": round(float(r[2]) / 1000.0, 6),
                }
                for r in cur.fetchall()
            ]

            cur.execute(
                f"""
                SELECT activity_type, COUNT(*), COALESCE(SUM(total_co2e_kg), 0)
                FROM calculated_outcomes
                {where_clause}
                GROUP BY activity_type
                ORDER BY SUM(total_co2e_kg) DESC;
                """,
                tuple(params),
            )
            by_type = [
                {
                    "activity_type": str(r[0]),
                    "activity_count": int(r[1]),
                    "total_co2e_kg": round(float(r[2]), 4),
                    "total_co2e_tonnes": round(float(r[2]) / 1000.0, 6),
                }
                for r in cur.fetchall()
            ]
    finally:
        conn.close()

    return {
        "total_records": int(total_records or 0),
        "total_co2e_kg": total_kg,
        "total_co2e_tonnes": round(total_kg / 1000.0, 6),
        "by_scope_category": by_cat,
        "by_activity_type": by_type,
    }


def fetch_dashboard_kpis_sql(user_email: str = None, is_admin: bool = False) -> dict:
    """Compute Dashboard KPI metrics directly in SQL without loading tables into pandas."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if scoped_email is not None:
                cur.execute(
                    "SELECT COUNT(*) FROM upload_batches WHERE LOWER(ingested_by_user) = %s;",
                    (scoped_email,),
                )
                batches_cnt = int(cur.fetchone()[0])
                cur.execute(
                    """
                    SELECT
                        COUNT(*) FILTER (WHERE status = 'calculated'),
                        COUNT(*) FILTER (WHERE status = 'needs_review'),
                        COALESCE(SUM(total_co2e_kg) FILTER (WHERE status = 'calculated'), 0)
                    FROM calculated_outcomes
                    WHERE LOWER(ingested_by_user) = %s;
                    """,
                    (scoped_email,),
                )
                calc_cnt, rev_cnt, total_kg_raw = cur.fetchone()
            else:
                cur.execute("SELECT COUNT(*) FROM upload_batches;")
                batches_cnt = int(cur.fetchone()[0])
                cur.execute(
                    """
                    SELECT
                        COUNT(*) FILTER (WHERE status = 'calculated'),
                        COUNT(*) FILTER (WHERE status = 'needs_review'),
                        COALESCE(SUM(total_co2e_kg) FILTER (WHERE status = 'calculated'), 0)
                    FROM calculated_outcomes;
                    """
                )
                calc_cnt, rev_cnt, total_kg_raw = cur.fetchone()

            cur.execute("SELECT COUNT(*) FROM emission_factors;")
            factors_cnt = int(cur.fetchone()[0])
    finally:
        conn.close()

    total_kg = round(float(total_kg_raw or 0.0), 4)
    return {
        "total_co2e_kg": total_kg,
        "total_co2e_tonnes": round(total_kg / 1000.0, 6),
        "ingested_batches": batches_cnt,
        "calculated_activities": int(calc_cnt or 0),
        "pending_review_items": int(rev_cnt or 0),
        "active_emission_factors": factors_cnt,
    }


def fetch_dashboard_by_category_sql(user_email: str = None, is_admin: bool = False) -> dict:
    """Compute Scope 3 Category 5/6/7 CO2e breakdown directly via SQL GROUP BY."""
    scoped_email = _require_user_scope(user_email, is_admin)
    cat_labels = {
        5: "Category 5 · Waste Generated in Operations",
        6: "Category 6 · Business Travel",
        7: "Category 7 · Employee Commuting",
    }
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if scoped_email is not None:
                cur.execute(
                    """
                    SELECT scope_category, COUNT(*), COALESCE(SUM(total_co2e_kg), 0)
                    FROM calculated_outcomes
                    WHERE status = 'calculated' AND LOWER(ingested_by_user) = %s AND scope_category IN (5, 6, 7)
                    GROUP BY scope_category;
                    """,
                    (scoped_email,),
                )
            else:
                cur.execute(
                    """
                    SELECT scope_category, COUNT(*), COALESCE(SUM(total_co2e_kg), 0)
                    FROM calculated_outcomes
                    WHERE status = 'calculated' AND scope_category IN (5, 6, 7)
                    GROUP BY scope_category;
                    """
                )
            grouped = {int(r[0]): (int(r[1]), round(float(r[2]), 4)) for r in cur.fetchall()}
    finally:
        conn.close()

    grand_total = round(sum(v[1] for v in grouped.values()), 4)
    breakdown = []
    for scope_num in (5, 6, 7):
        row_cnt, cat_kg = grouped.get(scope_num, (0, 0.0))
        share = round((cat_kg / grand_total) * 100.0, 2) if grand_total > 0 else 0.0
        breakdown.append({
            "scope_category": scope_num,
            "category_label": cat_labels[scope_num],
            "calculated_rows": row_cnt,
            "total_co2e_kg": cat_kg,
            "total_co2e_tonnes": round(cat_kg / 1000.0, 6),
            "share_percent": share,
        })
    return {"grand_total_co2e_kg": grand_total, "categories": breakdown}


def fetch_recent_uploads_sql(user_email: str = None, is_admin: bool = False, limit: int = 6) -> list[dict]:
    """Fetch recent upload batches directly with SQL ORDER BY + LIMIT."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if scoped_email is not None:
                cur.execute(
                    """
                    SELECT batch_id, filename, detected_category, total_records, upload_timestamp
                    FROM upload_batches
                    WHERE LOWER(ingested_by_user) = %s
                    ORDER BY upload_timestamp DESC, batch_id DESC
                    LIMIT %s;
                    """,
                    (scoped_email, int(limit)),
                )
            else:
                cur.execute(
                    """
                    SELECT batch_id, filename, detected_category, total_records, upload_timestamp
                    FROM upload_batches
                    ORDER BY upload_timestamp DESC, batch_id DESC
                    LIMIT %s;
                    """,
                    (int(limit),),
                )
            rows = cur.fetchall()
    finally:
        conn.close()

    return [
        {
            "batch_id": int(r[0]),
            "filename": r[1],
            "category": r[2],
            "total_records": int(r[3] or 0),
            "upload_timestamp": r[4].isoformat() if r[4] and hasattr(r[4], "isoformat") else None,
        }
        for r in rows
    ]


def fetch_calculated_outcomes(
    user_email: str = None,
    is_admin: bool = False,
    batch_id: int = None,
    only_calculated: bool = False,
    limit: int = 500,
    offset: int = 0,
) -> pd.DataFrame:
    """Fetch rows directly from calculated_outcomes (fail-closed per-user filter + SQL LIMIT/OFFSET)."""
    scoped_email = _require_user_scope(user_email, is_admin)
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
            params: list = []
            if scoped_email is not None:
                query += " AND LOWER(ingested_by_user) = %s"
                params.append(scoped_email)
            if batch_id is not None:
                query += " AND batch_id = %s"
                params.append(int(batch_id))
            if only_calculated:
                query += " AND status = 'calculated'"
            query += " ORDER BY activity_id DESC LIMIT %s OFFSET %s;"
            params.extend([int(limit), int(offset)])
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_review_items(
    user_email: str = None,
    is_admin: bool = False,
    batch_id: int = None,
    activity_id: int = None,
    limit: int = 500,
) -> pd.DataFrame:
    """Fetch needs_review rows with SQL WHERE + LIMIT pushdown (fail-closed per-user filter)."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT sa.activity_id, sa.batch_id, ub.filename, sa.detected_category,
                       sa.activity_type, sa.original_unit, sa.standard_value, sa.standard_unit,
                       sa.math_column, sa.calculation_formula, sa.sent_to_gemini,
                       sa.review_reason, sa.date_occurred, sa.department,
                       sa.employee_or_entity, sa.raw_payload
                FROM standardized_activities sa
                JOIN upload_batches ub ON sa.batch_id = ub.batch_id
                WHERE sa.status = 'needs_review'
            """
            params: list = []
            if scoped_email is not None:
                query += " AND LOWER(ub.ingested_by_user) = %s"
                params.append(scoped_email)
            if batch_id is not None:
                query += " AND sa.batch_id = %s"
                params.append(int(batch_id))
            if activity_id is not None:
                query += " AND sa.activity_id = %s"
                params.append(int(activity_id))
            query += " ORDER BY sa.activity_id DESC LIMIT %s;"
            params.append(int(limit))
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def fetch_review_summary_sql(user_email: str = None, is_admin: bool = False) -> dict:
    """Summarize pending Review List rows directly in SQL via GROUP BY."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if scoped_email is not None:
                cur.execute(
                    """
                    SELECT COALESCE(sa.review_reason, 'Unspecified'), COUNT(*)
                    FROM standardized_activities sa
                    JOIN upload_batches ub ON sa.batch_id = ub.batch_id
                    WHERE sa.status = 'needs_review' AND LOWER(ub.ingested_by_user) = %s
                    GROUP BY COALESCE(sa.review_reason, 'Unspecified')
                    ORDER BY COUNT(*) DESC;
                    """,
                    (scoped_email,),
                )
            else:
                cur.execute(
                    """
                    SELECT COALESCE(review_reason, 'Unspecified'), COUNT(*)
                    FROM standardized_activities
                    WHERE status = 'needs_review'
                    GROUP BY COALESCE(review_reason, 'Unspecified')
                    ORDER BY COUNT(*) DESC;
                    """
                )
            rows = cur.fetchall()
    finally:
        conn.close()

    by_reason = [{"review_reason": r[0], "count": int(r[1])} for r in rows]
    return {"pending_count": sum(item["count"] for item in by_reason), "by_reason": by_reason}


def update_emission_factor(factor_id: int, new_factor: float, changed_by: str, reason: str = "") -> dict:
    """Atomically update an emission factor, recalculate ALL historical rows using it, and log the change."""
    if new_factor < 0:
        raise ValueError("Emission factor must be zero or positive.")

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ef.activity_type, ef.unit, ef.co2e_factor, ds.source_name, ds.version_year
                FROM emission_factors ef
                JOIN data_sources ds ON ef.source_id = ds.id
                WHERE ef.factor_id = %s
                FOR UPDATE OF ef;
                """,
                (int(factor_id),),
            )
            row = cur.fetchone()
            if not row:
                raise ValueError(f"Factor ID {factor_id} not found.")

            activity_type, fac_unit, old_factor, src_name, src_year = (
                str(row[0]),
                str(row[1]),
                float(row[2]),
                str(row[3] or ""),
                row[4],
            )
            new_fac_float = float(new_factor)
            if new_fac_float == 0.0 and old_factor > 0.0 and activity_type != "bike":
                raise ValueError(
                    f"Cannot set non-zero emission factor '{activity_type}' to 0.0 (enter a positive value)."
                )

            cur.execute(
                "UPDATE emission_factors SET co2e_factor = %s WHERE factor_id = %s;",
                (new_fac_float, int(factor_id)),
            )

            # Fetch all historical calculated rows bound to this factor_id to recalculate accurately
            cur.execute(
                """
                SELECT ce.activity_id, sa.standard_value, sa.standard_unit, sa.calculation_formula
                FROM calculated_emissions ce
                JOIN standardized_activities sa ON ce.activity_id = sa.activity_id
                WHERE ce.factor_id = %s
                FOR UPDATE OF ce, sa;
                """,
                (int(factor_id),),
            )
            affected_rows = cur.fetchall()

            src_tag = f" [{src_name} {src_year}]" if src_name and src_year else (f" [{src_name}]" if src_name else "")
            new_factor_display = f"#{int(factor_id)} · {activity_type} ({new_fac_float:.6f} kg/{fac_unit}){src_tag}"

            for act_id, std_val_raw, std_unit_raw, old_formula in affected_rows:
                std_val = float(std_val_raw or 0.0)
                std_unit = str(std_unit_raw or fac_unit)
                co2_kg = round(std_val * new_fac_float, 4)
                co2_tonnes = round(co2_kg / 1000.0, 6)

                # Preserve unit conversion prefix (e.g. "200 miles -> ") if present
                prefix = ""
                if old_formula and " -> " in str(old_formula):
                    prefix = str(old_formula).split(" -> ", 1)[0] + " -> "
                new_formula = f"{prefix}{std_val:g} {std_unit} × {new_fac_float:.6f} kg/{fac_unit} = {co2_kg:,.4f} kg CO2e"

                cur.execute(
                    """
                    UPDATE calculated_emissions
                    SET total_co2e_kg = %s,
                        total_co2e_tonnes = %s,
                        calculated_at = CURRENT_TIMESTAMP
                    WHERE activity_id = %s;
                    """,
                    (co2_kg, co2_tonnes, int(act_id)),
                )
                cur.execute(
                    """
                    UPDATE standardized_activities
                    SET calculation_formula = %s
                    WHERE activity_id = %s;
                    """,
                    (new_formula, int(act_id)),
                )
                cur.execute(
                    """
                    UPDATE calculated_outcomes
                    SET co2e_factor = %s,
                        factor_unit = %s,
                        factor_used = %s,
                        calculation_formula = %s,
                        total_co2e_kg = %s,
                        total_co2e_tonnes = %s
                    WHERE activity_id = %s;
                    """,
                    (
                        new_fac_float,
                        fac_unit,
                        new_factor_display,
                        new_formula,
                        co2_kg,
                        co2_tonnes,
                        int(act_id),
                    ),
                )

            recalculated_count = len(affected_rows)
            cur.execute(
                """
                INSERT INTO factor_change_logs
                    (factor_id, activity_type, old_factor, new_factor, recalculated_rows, changed_by, reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    int(factor_id),
                    activity_type,
                    old_factor,
                    new_fac_float,
                    recalculated_count,
                    changed_by,
                    reason.strip() or None,
                ),
            )
        conn.commit()
        return {
            "factor_id": int(factor_id),
            "activity_type": activity_type,
            "old_factor": old_factor,
            "new_factor": new_fac_float,
            "recalculated_rows": recalculated_count,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def fetch_factor_change_logs(limit: int = 300) -> pd.DataFrame:
    """Fetch factor_change_logs ordered newest-first."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT log_id, factor_id, activity_type, old_factor, new_factor,
                       recalculated_rows, changed_by, reason, changed_at
                FROM factor_change_logs
                ORDER BY changed_at DESC, log_id DESC
                LIMIT %s;
                """,
                (int(limit),),
            )
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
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
    """Record user actions/errors in user_activity_logs (with structured error logging on DB failures)."""
    if not action_type:
        return None
    safe_email = str(user_email).strip()[:200] if user_email and str(user_email).strip() else "anonymous"
    safe_status = str(status).strip().upper()[:32] if status else "SUCCESS"
    safe_source = str(source).strip().upper()[:16] if source else "API"

    conn = None
    try:
        conn = get_connection()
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
        increment_metric("audit_logs_written_total")
        return int(log_id)
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        increment_metric("audit_log_failures_total")
        _log.exception(
            "CRITICAL: Failed writing audit log entry (action=%s, user=%s, status=%s)",
            action_type, safe_email, safe_status,
        )
        return None
    finally:
        if conn is not None:
            conn.close()


def fetch_user_activity_logs(
    user_email: str = None,
    is_admin: bool = False,
    action_type: str = None,
    status: str = None,
    limit: int = 300,
) -> pd.DataFrame:
    """Fetch user_activity_logs with SQL WHERE + LIMIT pushdown (fail-closed per-user filter)."""
    scoped_email = _require_user_scope(user_email, is_admin)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT log_id, user_email, user_role, action_type, status, source,
                       target_entity, target_id, details, created_at
                FROM user_activity_logs
                WHERE 1=1
            """
            params: list = []
            if scoped_email is not None:
                query += " AND LOWER(user_email) = %s"
                params.append(scoped_email)
            if action_type and action_type.strip():
                query += " AND action_type = %s"
                params.append(action_type.strip().upper())
            if status and status.strip():
                query += " AND status = %s"
                params.append(status.strip().upper())
            query += " ORDER BY created_at DESC, log_id DESC LIMIT %s;"
            params.append(int(limit))
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()
