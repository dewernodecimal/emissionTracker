import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from app.routes.deps import get_current_user
from app.services.calculation_service import (
    ingest_and_calculate_tables,
    resolve_review_activity,
)
from app.services.db_service import (
    fetch_activities_and_emissions,
    fetch_review_items,
    fetch_upload_batches,
    log_upload_batch,
)
from app.services.table_service import process_uploaded_bytes

router = APIRouter(tags=["Ingestion"])


class ResolveReviewRequest(BaseModel):
    factor_id: int = Field(..., description="Target emission_factors.factor_id to assign")
    standard_value: float = Field(..., ge=0.0, description="Standardized numeric activity value in the factor's unit")


def _clean_val(v):
    return None if (v is None or (isinstance(v, float) and pd.isna(v)) or pd.isna(v)) else v


@router.get("/batches", summary="List Uploaded Batches")
def get_upload_batches(current_user: dict = Depends(get_current_user)):
    """Return uploaded file batches (scoped to current employee, or all batches for Admin)."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_upload_batches(user_email=current_user["email"], is_admin=is_admin)
    if df.empty:
        return []
    out = []
    for _, r in df.iterrows():
        ts = r["upload_timestamp"]
        out.append({
            "batch_id": int(r["batch_id"]),
            "filename": r["filename"],
            "upload_timestamp": ts.isoformat() if pd.notna(ts) and hasattr(ts, "isoformat") else None,
            "total_records": int(r["total_records"]) if pd.notna(r["total_records"]) else 0,
            "file_size_bytes": int(r["file_size_bytes"]) if pd.notna(r["file_size_bytes"]) else 0,
            "raw_columns": r["raw_columns"],
            "ingested_by_user": r["ingested_by_user"],
            "category": _clean_val(r["detected_category"]),
            "confidence": round(float(r["confidence_score"]), 3) if pd.notna(r["confidence_score"]) else None,
            "decided_by": _clean_val(r["decided_by"]),
        })
    return out


@router.get("/emissions", summary="List Calculated Emissions (Factor Recorded Per Row)")
def get_calculated_emissions(current_user: dict = Depends(get_current_user)):
    """Return calculated Scope 3 emissions with their matched factor_id per row."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_activities_and_emissions(user_email=current_user["email"], is_admin=is_admin)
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
def get_review_list(current_user: dict = Depends(get_current_user)):
    """Return rows where no emission factor matched or unit/value required review."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_review_items(user_email=current_user["email"], is_admin=is_admin)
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


@router.post("/review/{activity_id}/resolve", summary="Approve & Calculate a Review List Row")
def resolve_review_item(
    activity_id: int,
    payload: ResolveReviewRequest,
    current_user: dict = Depends(get_current_user),
):
    """Assign an emission factor and standardized value to a Review List row and calculate CO2e."""
    is_admin = current_user.get("role") == "admin"
    try:
        result = resolve_review_activity(
            activity_id=activity_id,
            factor_id=payload.factor_id,
            standard_value=payload.standard_value,
            user_email=current_user["email"],
            is_admin=is_admin,
        )
        return {"message": "Review item resolved and calculated", **result}
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err))
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))


@router.post("/upload", summary="Upload File -> Classify, Map Columns, Convert Units & Calculate CO2e")
async def upload_and_classify(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Full multi-sheet pipeline: read_tables -> unpivot wide months -> ML/Gemini classify -> column map -> unit master -> calculate CO2e."""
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
    all_tables = parsed["tables"]
    clf = parsed["classification"]

    total_rows_all = sum(int(t["calc_df"].shape[0]) for t in all_tables)
    combined_cols = []
    for t in all_tables:
        for col in t["calc_df"].columns.tolist():
            if col not in combined_cols:
                combined_cols.append(col)

    batch_id = log_upload_batch(
        file.filename,
        df,
        content,
        current_user["email"],
        detected_category=clf["categories"],
        confidence_score=clf["confidence"],
        decided_by=clf["decided_by"],
        total_records_override=total_rows_all,
        all_columns=combined_cols,
    )

    calc_summary = None
    if clf["categories"] != "Unknown":
        calc_summary = ingest_and_calculate_tables(
            batch_id=batch_id,
            tables=all_tables,
        )

    return {
        "batch_id": batch_id,
        "filename": file.filename,
        "tables_found": len(all_tables),
        "skipped_title_text": parsed["primary_title"],
        "headers": combined_cols,
        "total_rows": total_rows_all,
        "rows": df.to_dict(orient="records"),
        "categories": clf["categories"],
        "confidence": clf["confidence"],
        "decided_by": clf["decided_by"],
        "reason": clf["reason"],
        "calculation": calc_summary,
    }
