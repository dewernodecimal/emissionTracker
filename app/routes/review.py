from typing import Optional
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from app.database import get_connection
from app.routes.deps import get_current_user
from app.schemas import ResolveReviewRequest
from app.services.calculation_service import resolve_review_activity
from app.services.db_service import fetch_review_items, log_user_activity

router = APIRouter(prefix="/review", tags=["5. Review List (Exceptions)"])


def _clean_val(v):
    return None if (v is None or (isinstance(v, float) and pd.isna(v)) or pd.isna(v)) else v


def _serialize_review_row(r) -> dict:
    scope_cat = int(r["detected_category"]) if pd.notna(r["detected_category"]) else None
    sent_gem = bool(r["sent_to_gemini"]) if pd.notna(r.get("sent_to_gemini")) and r.get("sent_to_gemini") is not None else False
    return {
        "activity_id": int(r["activity_id"]),
        "batch_id": int(r["batch_id"]),
        "filename": _clean_val(r["filename"]),
        "scope_category": scope_cat,
        "detected_category": scope_cat,
        "activity_type": _clean_val(r["activity_type"]),
        "math_column": _clean_val(r.get("math_column")) or "—",
        "standard_value": float(r["standard_value"]) if pd.notna(r["standard_value"]) else None,
        "standard_unit": _clean_val(r["standard_unit"]),
        "calculation_formula": _clean_val(r.get("calculation_formula")),
        "sent_to_gemini": sent_gem,
        "review_reason": _clean_val(r["review_reason"]),
        "date_occurred": str(r["date_occurred"]) if pd.notna(r.get("date_occurred")) else None,
        "department": _clean_val(r.get("department")),
        "employee_or_entity": _clean_val(r.get("employee_or_entity")),
        "raw_payload": r["raw_payload"] if isinstance(r["raw_payload"], dict) else None,
    }


@router.get("", summary="List Unmatched / Incomplete Review Items")
def list_review_items(
    batch_id: Optional[int] = Query(None, description="Optional filter by batch_id"),
    current_user: dict = Depends(get_current_user),
):
    """Return rows routed to the Review List where no factor matched or value/unit needed manual verification."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_review_items(user_email=current_user["email"], is_admin=is_admin)
    if df.empty:
        return []
    if batch_id is not None:
        df = df[df["batch_id"] == batch_id]
    return [_serialize_review_row(r) for _, r in df.iterrows()]


@router.get("/summary", summary="Group Pending Review Items by Reason")
def get_review_summary(current_user: dict = Depends(get_current_user)):
    """Summarize pending Review List rows grouped by review_reason and filename."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_review_items(user_email=current_user["email"], is_admin=is_admin)
    if df.empty:
        return {"pending_count": 0, "by_reason": []}

    reasons = (
        df.groupby("review_reason", dropna=False)["activity_id"]
        .count()
        .reset_index()
        .rename(columns={"activity_id": "count"})
        .sort_values("count", ascending=False)
    )
    return {
        "pending_count": int(len(df)),
        "by_reason": [
            {"review_reason": _clean_val(r["review_reason"]) or "Unspecified", "count": int(r["count"])}
            for _, r in reasons.iterrows()
        ],
    }


@router.get("/{activity_id}", summary="Get Single Review Item Details")
def get_review_item_detail(
    activity_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Inspect a single Review List row and its original raw spreadsheet payload."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_review_items(user_email=current_user["email"], is_admin=is_admin)
    matched = df[df["activity_id"] == activity_id] if not df.empty else pd.DataFrame()
    if matched.empty:
        raise HTTPException(status_code=404, detail=f"Review item #{activity_id} not found or already resolved.")
    return _serialize_review_row(matched.iloc[0])


@router.post("/{activity_id}/resolve", summary="Approve & Calculate a Review List Row")
def resolve_review_item(
    activity_id: int,
    payload: ResolveReviewRequest,
    current_user: dict = Depends(get_current_user),
):
    """Assign an emission factor and standardized value to a Review List row and move it to Calculated Emissions."""
    is_admin = current_user.get("role") == "admin"
    try:
        result = resolve_review_activity(
            activity_id=activity_id,
            factor_id=payload.factor_id,
            standard_value=payload.standard_value,
            user_email=current_user["email"],
            is_admin=is_admin,
        )
        log_user_activity(
            user_email=current_user["email"],
            action_type="UPDATE_ACTIVITY",
            user_role=current_user.get("role"),
            target_entity="activity",
            target_id=str(activity_id),
            details=f"Assigned factor #{payload.factor_id} ({payload.standard_value} std) -> {result['total_co2e_kg']} kg CO2e",
            status="SUCCESS",
        )
        return {"message": "Review item resolved and calculated", **result}
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err))
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))


@router.delete("/{activity_id}", summary="Dismiss / Delete an Invalid Review Item")
def delete_review_item(
    activity_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Remove an invalid or corrupted `needs_review` row from standardized_activities."""
    is_admin = current_user.get("role") == "admin"
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT sa.status, ub.ingested_by_user
                FROM standardized_activities sa
                JOIN upload_batches ub ON sa.batch_id = ub.batch_id
                WHERE sa.activity_id = %s;
                """,
                (activity_id,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail=f"Activity #{activity_id} not found.")
            if not is_admin and row[1] != current_user["email"]:
                raise HTTPException(status_code=403, detail="You can only delete review items from your own uploads.")
            if row[0] != "needs_review":
                raise HTTPException(status_code=400, detail=f"Activity #{activity_id} is already calculated.")

            cur.execute("DELETE FROM calculated_outcomes WHERE activity_id = %s;", (activity_id,))
            cur.execute("DELETE FROM standardized_activities WHERE activity_id = %s;", (activity_id,))
        conn.commit()
        log_user_activity(
            user_email=current_user["email"],
            action_type="DELETE_ACTIVITY",
            user_role=current_user.get("role"),
            target_entity="activity",
            target_id=str(activity_id),
            details=f"Deleted uncalculated activity #{activity_id}",
            status="SUCCESS",
        )
        return {"message": f"Review item #{activity_id} deleted."}
    finally:
        conn.close()
