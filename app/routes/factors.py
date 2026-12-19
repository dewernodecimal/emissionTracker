from typing import Optional
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from app.database import get_connection
from app.routes.deps import get_current_user, require_admin
from app.schemas import EmissionFactorOut, UpdateFactorRequest
from app.services.db_service import fetch_emission_factors, fetch_factor_change_logs, log_user_activity, update_emission_factor

router = APIRouter(prefix="/factors", tags=["7. Emission Factors (Admin)"])


@router.get("", response_model=list[EmissionFactorOut], summary="List Emission Factors (JWT Required)")
def list_emission_factors(
    scope_category: Optional[int] = Query(None, description="Optional filter by Scope 3 category: 5, 6, or 7"),
    current_user: dict = Depends(get_current_user),
):
    """Return seeded EPA GHG Hub, UK DEFRA & EPA WARM Scope 3 emission factors from PostgreSQL."""
    df = fetch_emission_factors(scope_category=scope_category)
    if df.empty:
        return []
    return [
        {
            "factor_id": int(r["factor_id"]),
            "source": r["source_name"],
            "source_name": r["source_name"],
            "version_year": int(r["version_year"]) if pd.notna(r["version_year"]) else None,
            "source_url": r["url"],
            "url": r["url"],
            "scope_category": int(r["scope_category"]),
            "category_name": r["category_name"],
            "activity_type": r["activity_type"],
            "unit": r["unit"],
            "co2e_factor": float(r["co2e_factor"]),
        }
        for _, r in df.iterrows()
    ]


@router.get("/logs", summary="List Emission Factor Change Logs (Admin Only)")
def get_factor_logs(admin_user: dict = Depends(require_admin)):
    """Return the governance audit trail of all administrator emission factor updates + recalculated row counts."""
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
            "recalculated_rows": int(r["recalculated_rows"]) if "recalculated_rows" in r and pd.notna(r["recalculated_rows"]) else 0,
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


@router.put("/{factor_id}", summary="Update Emission Factor & Recalculate Past Results (Admin Only)")
def edit_emission_factor(
    factor_id: int,
    payload: UpdateFactorRequest,
    admin_user: dict = Depends(require_admin),
):
    """Atomically update a Scope 3 emission factor, recalculate all historical records using it, and log in factor_change_logs."""
    try:
        res = update_emission_factor(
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
            details=(
                f"Updated factor #{factor_id} ({res['old_factor']:.6f} -> {payload.co2e_factor:.6f} kg), "
                f"recalculated {res['recalculated_rows']} past row(s) ({payload.reason or 'No reason specified'})"
            ),
        )
        return {
            "message": f"Factor #{factor_id} updated and {res['recalculated_rows']} historical row(s) recalculated.",
            "factor_id": factor_id,
            "new_co2e_factor": payload.co2e_factor,
            "recalculated_rows": res["recalculated_rows"],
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
        code = 404 if "not found" in str(err).lower() else 400
        raise HTTPException(status_code=code, detail=str(err))
