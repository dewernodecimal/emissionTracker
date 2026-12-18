from fastapi import APIRouter, Depends, Query
from app.routes.deps import get_current_user
from app.services.db_service import (
    fetch_dashboard_by_category_sql,
    fetch_dashboard_kpis_sql,
    fetch_recent_uploads_sql,
)

router = APIRouter(prefix="/dashboard", tags=["6. Dashboard & Analytics"])


@router.get("/kpis", summary="Get High-Level ESG Dashboard KPIs (SQL Aggregated)")
def get_dashboard_kpis(current_user: dict = Depends(get_current_user)):
    """Return top-level KPI metrics computed directly in PostgreSQL."""
    is_admin = current_user.get("role") == "admin"
    return fetch_dashboard_kpis_sql(user_email=current_user["email"], is_admin=is_admin)


@router.get("/by-category", summary="Get Scope 3 Category Breakdown for Charts (SQL GROUP BY)")
def get_emissions_by_category(current_user: dict = Depends(get_current_user)):
    """Return calculated CO2e and percentage share for Scope 3 Categories 5, 6, and 7."""
    is_admin = current_user.get("role") == "admin"
    return fetch_dashboard_by_category_sql(user_email=current_user["email"], is_admin=is_admin)


@router.get("/recent-uploads", summary="Get Recent Uploaded Files Feed (SQL LIMIT)")
def get_recent_uploads(
    limit: int = Query(6, ge=1, le=50, description="Number of recent uploads to return"),
    current_user: dict = Depends(get_current_user),
):
    """Return the latest ingested files directly via SQL ORDER BY + LIMIT."""
    is_admin = current_user.get("role") == "admin"
    return fetch_recent_uploads_sql(user_email=current_user["email"], is_admin=is_admin, limit=limit)
