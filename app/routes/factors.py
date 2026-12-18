from typing import Optional
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from app.database import get_connection
from app.routes.deps import get_current_user, require_admin
from app.schemas import EmissionFactorOut, UpdateFactorRequest
from app.services.db_service import fetch_factor_change_logs, log_user_activity, update_emission_factor

router = APIRouter(prefix="/factors", tags=["7. Emission Factors (Admin)"])


@router.get("", response_model=list[EmissionFactorOut], summary="List Emission Factors (JWT Required)")
def list_emission_factors(
    scope_category: Optional[int] = Query(None, description="Optional filter by Scope 3 category: 5, 6, or 7"),
    current_user: dict = Depends(get_current_user),
):
    """Return seeded EPA GHG Hub, UK DEFRA & EPA WARM Scope 3 emission factors from PostgreSQL."""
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
                "source_name": r[1],
                "version_year": r[2],
                "source_url": r[3],
                "url": r[3],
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


@router.get("/{factor_id}", summary="Get Single Emission Factor Detail (JWT Required)")
def get_factor_detail(
    factor_id: int,
    current_user: dict = Depends(get_current_user),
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
            "source_name": r[1],
            "version_year": r[2],
            "source_url": r[3],
            "url": r[3],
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
        log_user_activity(
            user_email=admin_user["email"],
            action_type="UPDATE_FACTOR",
            user_role=admin_user.get("role"),
            target_entity="emission_factor",
            target_id=str(factor_id),
            details=f"Updated factor #{factor_id} to {payload.co2e_factor:.6f} kg ({payload.reason or 'No reason specified'})",
        )
        return {
            "message": f"Factor #{factor_id} updated successfully.",
            "factor_id": factor_id,
            "new_co2e_factor": payload.co2e_factor,
            "changed_by": admin_user["email"],
        }
    except ValueError as err:
        log_user_activity(
            user_email=admin_user["email"],
            action_type="UPDATE_FACTOR_FAILED",
            user_role=admin_user.get("role"),
            target_entity="emission_factor",
            target_id=str(factor_id),
            details=str(err),
            status="FAILED",
        )
        raise HTTPException(status_code=404, detail=str(err))
