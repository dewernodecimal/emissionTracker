from typing import Optional
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from app.database import get_connection
from app.routes.deps import get_current_user
from app.services.db_service import fetch_upload_batches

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

            query = """
                SELECT sa.activity_id, sa.detected_category, sa.status, sa.activity_type,
                       sa.standard_value, sa.standard_unit, sa.review_reason,
                       ce.factor_id, ce.total_co2e_kg,
                       sa.math_column, sa.calculation_formula, sa.sent_to_gemini,
                       ef.co2e_factor, ef.unit
                FROM standardized_activities sa
                LEFT JOIN calculated_emissions ce ON sa.activity_id = ce.activity_id
                LEFT JOIN emission_factors ef ON ce.factor_id = ef.factor_id
                WHERE sa.batch_id = %s
            """
            params = [batch_id]
            if status:
                query += " AND sa.status = %s"
                params.append(status.strip())
            query += " ORDER BY sa.activity_id ASC;"
            cur.execute(query, tuple(params))
            rows = cur.fetchall()

        return [
            {
                "activity_id": r[0],
                "scope_category": r[1],
                "status": r[2],
                "activity_type": r[3],
                "standard_value": float(r[4]) if r[4] is not None else None,
                "standard_unit": r[5],
                "review_reason": r[6],
                "factor_id": r[7],
                "total_co2e_kg": float(r[8]) if r[8] is not None else None,
                "math_column": r[9] or "—",
                "calculation_formula": r[10],
                "sent_to_gemini": bool(r[11]) if r[11] is not None else False,
                "co2e_factor": float(r[12]) if r[12] is not None else None,
                "factor_unit": r[13],
            }
            for r in rows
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
                raise HTTPException(status_code=404, detail=f"Batch #{batch_id} not found.")
            if not is_admin and row[0] != current_user["email"]:
                raise HTTPException(status_code=403, detail="You can only delete batches that you uploaded.")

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
        return {"message": f"Batch #{batch_id} ('{row[1]}') and its child records deleted successfully."}
    finally:
        conn.close()
