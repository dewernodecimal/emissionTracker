import pandas as pd
from fastapi import APIRouter, File, UploadFile, HTTPException
from app.database import get_connection
from app.services.db_service import (
    log_upload_batch,
    fetch_activities_and_emissions,
    fetch_review_items,
)
from app.services.table_service import process_uploaded_bytes
from app.services.calculation_service import ingest_and_calculate_batch

router = APIRouter(tags=["Ingestion"])


@router.get("/batches", summary="List Uploaded Batches")
def get_upload_batches():
    """Return all uploaded file batches logged in PostgreSQL."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT batch_id, filename, upload_timestamp, total_records,
                       file_size_bytes, raw_columns, ingested_by_user,
                       detected_category, confidence_score, decided_by
                FROM upload_batches
                ORDER BY upload_timestamp DESC;
            """)
            rows = cur.fetchall()
        return [
            {
                "batch_id": r[0],
                "filename": r[1],
                "upload_timestamp": r[2].isoformat() if r[2] else None,
                "total_records": r[3],
                "file_size_bytes": r[4],
                "raw_columns": r[5],
                "ingested_by_user": r[6],
                "category": r[7],
                "confidence": round(float(r[8]), 3) if r[8] is not None else None,
                "decided_by": r[9],
            }
            for r in rows
        ]
    finally:
        conn.close()


def _clean_val(v):
    return None if (v is None or (isinstance(v, float) and pd.isna(v)) or pd.isna(v)) else v


@router.get("/emissions", summary="List Calculated Emissions (Factor Recorded Per Row)")
def get_calculated_emissions():
    """Return all calculated Scope 3 emissions with their matched factor_id per row."""
    df = fetch_activities_and_emissions()
    if df.empty:
        return []
    out = []
    for _, r in df.iterrows():
        out.append({
            "activity_id": int(r["activity_id"]),
            "batch_id": int(r["batch_id"]),
            "scope_category": int(r["detected_category"]) if pd.notna(r["detected_category"]) else None,
            "activity_type": _clean_val(r["activity_type"]),
            "standard_value": float(r["standard_value"]) if pd.notna(r["standard_value"]) else None,
            "standard_unit": _clean_val(r["standard_unit"]),
            "factor_id": int(r["factor_id"]),
            "co2e_factor": float(r["co2e_factor"]),
            "total_co2e_kg": float(r["total_co2e_kg"]),
            "total_co2e_tonnes": float(r["total_co2e_tonnes"]),
            "date_occurred": str(r["date_occurred"]) if pd.notna(r["date_occurred"]) else None,
            "department": _clean_val(r["department"]),
            "employee_or_entity": _clean_val(r["employee_or_entity"]),
        })
    return out


@router.get("/review", summary="List Unmatched Rows in Review List")
def get_review_list():
    """Return all rows where no emission factor matched or unit/value required review."""
    df = fetch_review_items()
    if df.empty:
        return []
    out = []
    for _, r in df.iterrows():
        out.append({
            "activity_id": int(r["activity_id"]),
            "batch_id": int(r["batch_id"]),
            "filename": _clean_val(r["filename"]),
            "activity_type": _clean_val(r["activity_type"]),
            "standard_value": float(r["standard_value"]) if pd.notna(r["standard_value"]) else None,
            "standard_unit": _clean_val(r["standard_unit"]),
            "review_reason": _clean_val(r["review_reason"]),
            "raw_payload": r["raw_payload"] if isinstance(r["raw_payload"], dict) else None,
        })
    return out


import pandas as pd


@router.post("/upload", summary="Upload File -> Classify, Map Columns, Convert Units & Calculate CO2e")
async def upload_and_classify(file: UploadFile = File(...), ingested_by: str = "api_user"):
    """Full pipeline: read_tables -> ML/Gemini classify -> fuzzy/Gemini column map -> unit master -> calculate CO2e."""
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")

    try:
        parsed = process_uploaded_bytes(file.filename, content)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))
    except Exception as err:
        raise HTTPException(status_code=400, detail=f"Could not parse '{file.filename}': {err}")

    if not parsed["has_table"]:
        raise HTTPException(status_code=422, detail=parsed["message"])

    df = parsed["primary_df"]
    clf = parsed["classification"]
    batch_id = log_upload_batch(
        file.filename,
        df,
        content,
        ingested_by,
        detected_category=clf["categories"],
        confidence_score=clf["confidence"],
        decided_by=clf["decided_by"],
    )

    calc_summary = None
    if clf["categories"] != "Unknown":
        calc_summary = ingest_and_calculate_batch(
            batch_id=batch_id,
            df=df,
            detected_category=clf["categories"],
            confidence_score=clf["confidence"],
        )

    return {
        "batch_id": batch_id,
        "filename": file.filename,
        "tables_found": len(parsed["tables"]),
        "skipped_title_text": parsed["primary_title"],
        "headers": df.columns.tolist(),
        "total_rows": int(df.shape[0]),
        "rows": df.to_dict(orient="records"),
        "categories": clf["categories"],
        "confidence": clf["confidence"],
        "decided_by": clf["decided_by"],
        "reason": clf["reason"],
        "calculation": calc_summary,
    }
