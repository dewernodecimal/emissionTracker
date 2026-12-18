from typing import Optional
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from app.database import get_connection
from app.routes.deps import get_current_user
from app.services.db_service import fetch_upload_batches, fetch_calculated_outcomes, log_user_activity

router = APIRouter(prefix="/batches", tags=["3. Upload Batches"])


def _clean_val(v):
    return None if (v is None or (isinstance(v, float) and pd.isna(v)) or pd.isna(v)) else v


def _serialize_batch_row(r) -> dict:
    ts = r["upload_timestamp"]
    cat = _clean_val(r["detected_category"])
    conf = round(float(r["confidence_score"]), 3) if pd.notna(r["confidence_score"]) else None
    return {
        "batch_id": int(r["batch_id"]),
        "filename": r["filename"],
        "upload_timestamp": ts.isoformat() if pd.notna(ts) and hasattr(ts, "isoformat") else None,
        "total_records": int(r["total_records"]) if pd.notna(r["total_records"]) else 0,
        "file_size_bytes": int(r["file_size_bytes"]) if pd.notna(r["file_size_bytes"]) else 0,
        "file_hash_sha256": _clean_val(r.get("file_hash_sha256")),
        "raw_columns": r["raw_columns"],
        "ingested_by_user": r["ingested_by_user"],
        "category": cat,
        "detected_category": cat,
        "confidence": conf,
        "confidence_score": conf,
    }


@router.get("", summary="List Uploaded Batches")
def list_batches(
    category: Optional[str] = Query(None, description="Optional category filter: Travel, Commute, or Waste"),
    limit: int = Query(100, ge=1, le=500, description="Maximum number of batches to return"),
    current_user: dict = Depends(get_current_user),
):
    """List uploaded file batches (scoped to the logged-in employee, or all company batches for Admin)."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_upload_batches(user_email=current_user["email"], is_admin=is_admin)
    if df.empty:
        return []
    if category:
        df = df[df["detected_category"].fillna("").str.contains(category.strip(), case=False, na=False)]
    return [_serialize_batch_row(r) for _, r in df.head(limit).iterrows()]


@router.get("/{batch_id}", summary="Get Single Batch Details")
def get_batch_detail(
    batch_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Return full audit metadata, SHA-256 hash, and detected schema columns for one upload batch."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_upload_batches(user_email=current_user["email"], is_admin=is_admin)
    matched = df[df["batch_id"] == batch_id] if not df.empty else pd.DataFrame()
    if matched.empty:
        raise HTTPException(status_code=404, detail=f"Batch #{batch_id} not found or access denied.")
    return _serialize_batch_row(matched.iloc[0])


@router.get("/{batch_id}/activities", summary="List All Activities Inside a Batch")
def get_batch_activities(
    batch_id: int,
    status: Optional[str] = Query(None, description="Filter by status: 'calculated' or 'needs_review'"),
    current_user: dict = Depends(get_current_user),
):
    """Return all standardized activity rows (both calculated and review items) belonging to a specific batch."""
    is_admin = current_user.get("role") == "admin"
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT ingested_by_user FROM upload_batches WHERE batch_id = %s;", (batch_id,))
            owner = cur.fetchone()
            if not owner:
                raise HTTPException(status_code=404, detail=f"Batch #{batch_id} not found.")
            if not is_admin and owner[0] != current_user["email"]:
                raise HTTPException(status_code=403, detail="Access denied to another user's batch.")

            df_out = fetch_calculated_outcomes(
                user_email=current_user["email"],
                is_admin=is_admin,
                batch_id=batch_id,
                only_calculated= (status and status.strip() == "calculated"),
                limit=2000,
            )

        if df_out.empty:
            return []
        if status and status.strip() != "calculated":
            df_out = df_out[df_out["status"] == status.strip()]

        return [
            {
                "outcome_id": int(r["outcome_id"]),
                "activity_id": int(r["activity_id"]),
                "scope_category": int(r["scope_category"]) if pd.notna(r["scope_category"]) else None,
                "status": r["status"],
                "raw_activity": _clean_val(r.get("raw_activity")),
                "activity_type": _clean_val(r["activity_type"]),
                "original_unit": _clean_val(r.get("original_unit")) or "—",
                "standard_value": float(r["standard_value"]) if pd.notna(r["standard_value"]) else None,
                "standard_unit": _clean_val(r["standard_unit"]),
                "uncalculated_reason": _clean_val(r.get("uncalculated_reason")),
                "review_reason": _clean_val(r.get("uncalculated_reason")),
                "factor_id": int(r["factor_id"]) if pd.notna(r["factor_id"]) else None,
                "factor_used": _clean_val(r.get("factor_used")) or "— (Not Calculated)",
                "total_co2e_kg": float(r["total_co2e_kg"]) if pd.notna(r["total_co2e_kg"]) else None,
                "math_column": _clean_val(r.get("math_column")) or "—",
                "calculation_formula": _clean_val(r.get("calculation_formula")),
                "sent_to_gemini": bool(r["sent_to_gemini"]) if pd.notna(r["sent_to_gemini"]) else False,
                "co2e_factor": float(r["co2e_factor"]) if pd.notna(r["co2e_factor"]) else None,
                "factor_unit": _clean_val(r.get("factor_unit")),
            }
            for _, r in df_out.iterrows()
        ]
    finally:
        conn.close()


@router.delete("/{batch_id}", summary="Delete Uploaded Batch & Child Emissions")
def delete_batch(
    batch_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Delete an upload batch along with all standardized activities and calculated emissions created by it."""
    is_admin = current_user.get("role") == "admin"
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT ingested_by_user, filename FROM upload_batches WHERE batch_id = %s;", (batch_id,))
            row = cur.fetchone()
            if not row:
                log_user_activity(
                    user_email=current_user["email"],
                    action_type="DELETE_BATCH_FAILED",
                    user_role=current_user.get("role"),
                    target_entity="upload_batch",
                    target_id=str(batch_id),
                    details=f"Batch #{batch_id} not found for deletion",
                    status="FAILED",
                )
                raise HTTPException(status_code=404, detail=f"Batch #{batch_id} not found.")
            if not is_admin and row[0] != current_user["email"]:
                log_user_activity(
                    user_email=current_user["email"],
                    action_type="DELETE_BATCH_DENIED",
                    user_role=current_user.get("role"),
                    target_entity="upload_batch",
                    target_id=str(batch_id),
                    details=f"Attempted to delete another user's batch #{batch_id} ('{row[1]}')",
                    status="DENIED",
                )
                raise HTTPException(status_code=403, detail="You can only delete batches that you uploaded.")

            cur.execute("DELETE FROM calculated_outcomes WHERE batch_id = %s;", (batch_id,))
            cur.execute(
                """
                DELETE FROM calculated_emissions
                WHERE activity_id IN (SELECT activity_id FROM standardized_activities WHERE batch_id = %s);
                """,
                (batch_id,),
            )
            cur.execute("DELETE FROM standardized_activities WHERE batch_id = %s;", (batch_id,))
            cur.execute("DELETE FROM upload_batches WHERE batch_id = %s;", (batch_id,))
        conn.commit()
        log_user_activity(
            user_email=current_user["email"],
            action_type="DELETE_BATCH",
            user_role=current_user.get("role"),
            target_entity="upload_batch",
            target_id=str(batch_id),
            details=f"Deleted uploaded batch #{batch_id} ('{row[1]}') and its standardized/calculated records",
        )
        return {"message": f"Batch #{batch_id} ('{row[1]}') and its child records deleted successfully."}
    finally:
        conn.close()
