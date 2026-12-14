import pandas as pd
from fastapi import APIRouter, Depends, Query
from app.routes.deps import get_current_user
from app.services.db_service import (
    fetch_activities_and_emissions,
    fetch_emission_factors,
    fetch_review_items,
    fetch_upload_batches,
)

router = APIRouter(prefix="/dashboard", tags=["6. Dashboard & Analytics"])

CAT_LABELS = {
    5: "Category 5 · Waste Generated in Operations",
    6: "Category 6 · Business Travel",
    7: "Category 7 · Employee Commuting",
}


@router.get("/kpis", summary="Get High-Level ESG Dashboard KPIs")
def get_dashboard_kpis(current_user: dict = Depends(get_current_user)):
    """Return top-level KPI metrics matching the ESG Overview dashboard cards."""
    is_admin = current_user.get("role") == "admin"
    email = current_user["email"]

    df_batches = fetch_upload_batches(user_email=email, is_admin=is_admin)
    df_act = fetch_activities_and_emissions(user_email=email, is_admin=is_admin)
    df_rev = fetch_review_items(user_email=email, is_admin=is_admin)
    df_fac = fetch_emission_factors()

    total_kg = float(pd.to_numeric(df_act["total_co2e_kg"], errors="coerce").fillna(0.0).sum()) if not df_act.empty else 0.0

    return {
        "total_co2e_kg": round(total_kg, 4),
        "total_co2e_tonnes": round(total_kg / 1000.0, 6),
        "ingested_batches": int(len(df_batches)),
        "calculated_activities": int(len(df_act)),
        "pending_review_items": int(len(df_rev)),
        "active_emission_factors": int(len(df_fac)),
    }


@router.get("/by-category", summary="Get Scope 3 Category Breakdown for Charts")
def get_emissions_by_category(current_user: dict = Depends(get_current_user)):
    """Return calculated CO2e and percentage share for Scope 3 Categories 5, 6, and 7."""
    is_admin = current_user.get("role") == "admin"
    df_act = fetch_activities_and_emissions(user_email=current_user["email"], is_admin=is_admin)
    if not df_act.empty:
        df_act["co2_num"] = pd.to_numeric(df_act["total_co2e_kg"], errors="coerce").fillna(0.0)
    grand_total = float(df_act["co2_num"].sum()) if not df_act.empty else 0.0

    breakdown = []
    for scope_num in (5, 6, 7):
        if df_act.empty:
            cat_kg, row_cnt = 0.0, 0
        else:
            sub = df_act[df_act["detected_category"] == scope_num]
            cat_kg = round(float(sub["co2_num"].sum()), 4)
            row_cnt = int(len(sub))
        share = round((cat_kg / grand_total) * 100.0, 2) if grand_total > 0 else 0.0
        breakdown.append({
            "scope_category": scope_num,
            "category_label": CAT_LABELS[scope_num],
            "calculated_rows": row_cnt,
            "total_co2e_kg": cat_kg,
            "total_co2e_tonnes": round(cat_kg / 1000.0, 6),
            "share_percent": share,
        })
    return {"grand_total_co2e_kg": round(grand_total, 4), "categories": breakdown}


@router.get("/recent-uploads", summary="Get Recent Uploaded Files Feed")
def get_recent_uploads(
    limit: int = Query(6, ge=1, le=50, description="Number of recent uploads to return"),
    current_user: dict = Depends(get_current_user),
):
    """Return the latest ingested files registered in PostgreSQL."""
    is_admin = current_user.get("role") == "admin"
    df_batches = fetch_upload_batches(user_email=current_user["email"], is_admin=is_admin)
    if df_batches.empty:
        return []
    out = []
    for _, r in df_batches.head(limit).iterrows():
        ts = r["upload_timestamp"]
        out.append({
            "batch_id": int(r["batch_id"]),
            "filename": r["filename"],
            "category": None if pd.isna(r["detected_category"]) else r["detected_category"],
            "total_records": int(r["total_records"]) if pd.notna(r["total_records"]) else 0,
            "upload_timestamp": ts.isoformat() if pd.notna(ts) and hasattr(ts, "isoformat") else None,
        })
    return out
