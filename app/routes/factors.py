import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.database import get_connection
from app.routes.deps import require_admin
from app.services.db_service import fetch_factor_change_logs, update_emission_factor

router = APIRouter(tags=["Reference Data (Admin)"])


class UpdateFactorRequest(BaseModel):
    co2e_factor: float = Field(..., ge=0.0, description="Updated CO2e conversion factor (kg CO2e per unit)")
    reason: str = Field("", description="Audit justification for updating this emission factor")


@router.get("/factors", summary="List Emission Factors (Admin Only)")
def get_emission_factors(admin_user: dict = Depends(require_admin)):
    """Return all seeded EPA/DEFRA Scope 3 emission factors from PostgreSQL."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT ef.factor_id, ds.source_name, ef.scope_category,
                       ef.category_name, ef.activity_type, ef.unit, ef.co2e_factor
                FROM emission_factors ef
                JOIN data_sources ds ON ef.source_id = ds.id
                ORDER BY ef.scope_category, ef.activity_type;
            """)
            rows = cur.fetchall()
        return [
            {
                "factor_id": r[0],
                "source": r[1],
                "scope_category": r[2],
                "category_name": r[3],
                "activity_type": r[4],
                "unit": r[5],
                "co2e_factor": float(r[6]),
            }
            for r in rows
        ]
    finally:
        conn.close()


@router.put("/factors/{factor_id}", summary="Update Emission Factor (Admin Only)")
def edit_emission_factor(
    factor_id: int,
    payload: UpdateFactorRequest,
    admin_user: dict = Depends(require_admin),
):
    """Update a Scope 3 emission factor and record an audit entry in factor_change_logs."""
    try:
        update_emission_factor(
            factor_id=factor_id,
            new_factor=payload.co2e_factor,
            changed_by=admin_user["email"],
            reason=payload.reason,
        )
        return {
            "message": f"Factor #{factor_id} updated successfully.",
            "factor_id": factor_id,
            "new_co2e_factor": payload.co2e_factor,
            "changed_by": admin_user["email"],
        }
    except ValueError as err:
        raise HTTPException(status_code=404, detail=str(err))


@router.get("/factors/logs", summary="List Emission Factor Change Logs (Admin Only)")
def get_factor_logs(admin_user: dict = Depends(require_admin)):
    """Return the governance audit trail of all emission factor updates."""
    df = fetch_factor_change_logs()
    if df.empty:
        return []
    out = []
    for _, r in df.iterrows():
        ts = r["changed_at"]
        out.append({
            "log_id": int(r["log_id"]),
            "factor_id": int(r["factor_id"]),
            "activity_type": r["activity_type"],
            "old_factor": float(r["old_factor"]),
            "new_factor": float(r["new_factor"]),
            "changed_by": r["changed_by"],
            "reason": None if pd.isna(r["reason"]) else r["reason"],
            "changed_at": ts.isoformat() if pd.notna(ts) and hasattr(ts, "isoformat") else None,
        })
    return out
