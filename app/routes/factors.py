from typing import Optional
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from app.database import get_connection
from app.routes.deps import require_admin
from app.services.db_service import fetch_factor_change_logs, update_emission_factor

router = APIRouter(prefix="/factors", tags=["7. Emission Factors (Admin)"])


class UpdateFactorRequest(BaseModel):
    co2e_factor: float = Field(..., ge=0.0, description="Updated CO2e conversion factor (kg CO2e per unit)")
    reason: str = Field("", description="Audit justification for updating this emission factor")


@router.get("", summary="List Emission Factors (Admin Only)")
def list_emission_factors(
    scope_category: Optional[int] = Query(None, description="Optional filter by Scope 3 category: 5, 6, or 7"),
    admin_user: dict = Depends(require_admin),
):
    """Return seeded EPA GHG Hub & UK DEFRA Scope 3 emission factors from PostgreSQL."""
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
            params = []
            if scope_category is not None:
                query += " WHERE ef.scope_category = %s"
                params.append(scope_category)
            query += " ORDER BY ef.scope_category, ef.activity_type;"
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
        return [
            {
                "factor_id": r[0],
                "source": r[1],
                "version_year": r[2],
                "source_url": r[3],
                "scope_category": r[4],
                "category_name": r[5],
                "activity_type": r[6],
                "unit": r[7],
                "co2e_factor": float(r[8]),
            }
            for r in rows
        ]
    finally:
        conn.close()


@router.get("/logs", summary="List Emission Factor Change Logs (Admin Only)")
def get_factor_logs(admin_user: dict = Depends(require_admin)):
    """Return the governance audit trail of all administrator emission factor updates."""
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


@router.get("/{factor_id}", summary="Get Single Emission Factor Detail (Admin Only)")
def get_factor_detail(
    factor_id: int,
    admin_user: dict = Depends(require_admin),
):
    """Return full details and official EPA/DEFRA source metadata for a single emission factor."""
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
                WHERE ef.factor_id = %s;
                """,
                (factor_id,),
            )
            r = cur.fetchone()
        if not r:
            raise HTTPException(status_code=404, detail=f"Factor #{factor_id} not found.")
        return {
            "factor_id": r[0],
            "source": r[1],
            "version_year": r[2],
            "source_url": r[3],
            "scope_category": r[4],
            "category_name": r[5],
            "activity_type": r[6],
            "unit": r[7],
            "co2e_factor": float(r[8]),
        }
    finally:
        conn.close()


@router.put("/{factor_id}", summary="Update Emission Factor (Admin Only)")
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
