from typing import Optional
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from app.routes.deps import get_current_user
from app.services.db_service import fetch_activities_and_emissions, fetch_calculated_outcomes

router = APIRouter(prefix="/emissions", tags=["4. Calculated Emissions"])

SCOPE_LABELS = {
    5: "Category 5: Waste Generated in Operations",
    6: "Category 6: Business Travel",
    7: "Category 7: Employee Commuting",
}


def _clean_val(v):
    return None if (v is None or (isinstance(v, float) and pd.isna(v)) or pd.isna(v)) else v


def _serialize_emission_row(r, include_payload: bool = False) -> dict:
    std_val = float(r["standard_value"]) if pd.notna(r["standard_value"]) else 0.0
    fac_val = float(r["co2e_factor"])
    co2_kg = float(r["total_co2e_kg"])
    std_unit = _clean_val(r["standard_unit"]) or ""
    fac_unit = _clean_val(r.get("factor_unit")) or std_unit
    scope_cat = int(r["detected_category"]) if pd.notna(r["detected_category"]) else None
    default_formula = f"{std_val:g} {std_unit} × {fac_val:.6f} kg/{fac_unit} = {co2_kg:,.4f} kg CO2e"
    stored_formula = _clean_val(r.get("calculation_formula")) or default_formula
    sent_gem = bool(r["sent_to_gemini"]) if pd.notna(r.get("sent_to_gemini")) and r.get("sent_to_gemini") is not None else False
    item = {
        "outcome_id": int(r["outcome_id"]) if "outcome_id" in r and pd.notna(r.get("outcome_id")) else int(r["activity_id"]),
        "activity_id": int(r["activity_id"]),
        "batch_id": int(r["batch_id"]),
        "filename": _clean_val(r.get("filename")),
        "scope_category": scope_cat,
        "detected_category": scope_cat,
        "raw_activity": _clean_val(r.get("raw_activity")) or _clean_val(r["activity_type"]),
        "activity_type": _clean_val(r["activity_type"]),
        "math_column": _clean_val(r.get("math_column")) or "—",
        "original_unit": _clean_val(r.get("original_unit")) or std_unit or "—",
        "standard_value": std_val,
        "standard_unit": std_unit,
        "factor_id": int(r["factor_id"]),
        "factor_used": _clean_val(r.get("factor_used")) or f"#{int(r['factor_id'])} ({fac_val:.6f} kg/{fac_unit})",
        "co2e_factor": fac_val,
        "factor_unit": fac_unit,
        "calculation_formula": stored_formula,
        "total_co2e_kg": co2_kg,
        "total_co2e_tonnes": float(r["total_co2e_tonnes"]),
        "sent_to_gemini": sent_gem,
        "date_occurred": str(r["date_occurred"]) if pd.notna(r["date_occurred"]) else None,
        "department": _clean_val(r["department"]),
        "employee_or_entity": _clean_val(r["employee_or_entity"]),
    }
    if include_payload:
        item["raw_payload"] = r["raw_payload"] if isinstance(r["raw_payload"], dict) else None
    return item


@router.get("", summary="List Calculated Emissions (With Filters)")
def list_calculated_emissions(
    scope_category: Optional[int] = Query(None, description="Filter by GHG Scope 3 category: 5, 6, or 7"),
    batch_id: Optional[int] = Query(None, description="Filter by source upload batch_id"),
    activity_type: Optional[str] = Query(None, description="Filter by normalized activity_type (e.g. flight_short, hotel_stay)"),
    limit: int = Query(200, ge=1, le=2000, description="Maximum rows to return"),
    current_user: dict = Depends(get_current_user),
):
    """Return calculated Scope 3 emission rows with their matched factor_id recorded per row."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_activities_and_emissions(user_email=current_user["email"], is_admin=is_admin)
    if df.empty:
        return []
    if scope_category is not None:
        df = df[df["detected_category"] == scope_category]
    if batch_id is not None:
        df = df[df["batch_id"] == batch_id]
    if activity_type:
        df = df[df["activity_type"].astype(str).str.lower() == activity_type.strip().lower()]
    return [_serialize_emission_row(r) for _, r in df.head(limit).iterrows()]


@router.get("/outcomes", summary="List All Rows from Flattened Calculated Outcomes Table")
def list_calculated_outcomes(
    batch_id: Optional[int] = Query(None, description="Optional filter by source batch_id"),
    only_calculated: bool = Query(False, description="Set true to exclude uncalculated rows"),
    limit: int = Query(500, ge=1, le=2000),
    current_user: dict = Depends(get_current_user),
):
    """Read directly from calculated_outcomes (the UI-ready flattened outcomes ledger, including unit conversion and uncalculated diagnostics)."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_calculated_outcomes(
        user_email=current_user["email"],
        is_admin=is_admin,
        batch_id=batch_id,
        only_calculated=only_calculated,
        limit=limit,
    )
    if df.empty:
        return []
    out = []
    for _, r in df.iterrows():
        out.append({
            "outcome_id": int(r["outcome_id"]),
            "activity_id": int(r["activity_id"]),
            "batch_id": int(r["batch_id"]),
            "filename": _clean_val(r.get("filename")),
            "scope_category": int(r["scope_category"]) if pd.notna(r["scope_category"]) else None,
            "status": r["status"],
            "raw_activity": _clean_val(r.get("raw_activity")) or _clean_val(r["activity_type"]),
            "activity_type": _clean_val(r["activity_type"]),
            "math_column": _clean_val(r.get("math_column")) or "—",
            "original_unit": _clean_val(r.get("original_unit")) or "—",
            "standard_value": float(r["standard_value"]) if pd.notna(r["standard_value"]) else None,
            "standard_unit": _clean_val(r.get("standard_unit")) or "—",
            "factor_id": int(r["factor_id"]) if pd.notna(r["factor_id"]) else None,
            "factor_used": _clean_val(r.get("factor_used")) or "— (Not Calculated)",
            "co2e_factor": float(r["co2e_factor"]) if pd.notna(r["co2e_factor"]) else None,
            "factor_unit": _clean_val(r.get("factor_unit")),
            "calculation_formula": _clean_val(r.get("calculation_formula")) or "—",
            "total_co2e_kg": float(r["total_co2e_kg"]) if pd.notna(r["total_co2e_kg"]) else None,
            "total_co2e_tonnes": float(r["total_co2e_tonnes"]) if pd.notna(r["total_co2e_tonnes"]) else None,
            "sent_to_gemini": bool(r["sent_to_gemini"]) if pd.notna(r["sent_to_gemini"]) else False,
            "uncalculated_reason": _clean_val(r.get("uncalculated_reason")),
            "date_occurred": str(r["date_occurred"]) if pd.notna(r["date_occurred"]) else None,
            "department": _clean_val(r.get("department")),
            "employee_or_entity": _clean_val(r.get("employee_or_entity")),
        })
    return out


@router.get("/summary", summary="Aggregated Emissions Summary by Category & Activity Type")
def get_emissions_summary(current_user: dict = Depends(get_current_user)):
    """Aggregate calculated CO2e totals (kg & metric tonnes) across Scope 3 categories and activity types."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_activities_and_emissions(user_email=current_user["email"], is_admin=is_admin)
    if df.empty:
        return {
            "total_records": 0,
            "total_co2e_kg": 0.0,
            "total_co2e_tonnes": 0.0,
            "by_scope_category": [],
            "by_activity_type": [],
        }

    df["co2_num"] = pd.to_numeric(df["total_co2e_kg"], errors="coerce").fillna(0.0)
    total_kg = round(float(df["co2_num"].sum()), 4)

    by_cat = []
    for cat_id, grp in df.groupby("detected_category"):
        cat_kg = round(float(grp["co2_num"].sum()), 4)
        by_cat.append({
            "scope_category": int(cat_id),
            "label": SCOPE_LABELS.get(int(cat_id), f"Category {cat_id}"),
            "activity_count": int(len(grp)),
            "total_co2e_kg": cat_kg,
            "total_co2e_tonnes": round(cat_kg / 1000.0, 6),
        })

    by_type = []
    for act_t, grp in df.groupby("activity_type"):
        t_kg = round(float(grp["co2_num"].sum()), 4)
        by_type.append({
            "activity_type": str(act_t),
            "activity_count": int(len(grp)),
            "total_co2e_kg": t_kg,
            "total_co2e_tonnes": round(t_kg / 1000.0, 6),
        })
    by_type.sort(key=lambda x: x["total_co2e_kg"], reverse=True)

    return {
        "total_records": int(len(df)),
        "total_co2e_kg": total_kg,
        "total_co2e_tonnes": round(total_kg / 1000.0, 6),
        "by_scope_category": by_cat,
        "by_activity_type": by_type,
    }


@router.get("/{activity_id}", summary="Get Single Calculated Emission & Formula Audit")
def get_emission_detail(
    activity_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Inspect a single calculated activity row, its exact multiplication formula, and original spreadsheet row."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_activities_and_emissions(user_email=current_user["email"], is_admin=is_admin)
    matched = df[df["activity_id"] == activity_id] if not df.empty else pd.DataFrame()
    if matched.empty:
        raise HTTPException(status_code=404, detail=f"Calculated activity #{activity_id} not found or access denied.")
    return _serialize_emission_row(matched.iloc[0], include_payload=True)
