from typing import Optional
import pandas as pd
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from app.routes.deps import get_current_user
from app.services.db_service import fetch_user_activity_logs, log_user_activity

router = APIRouter(prefix="/logs", tags=["9. User Activity Logs"])


class UIEventLogRequest(BaseModel):
    action_type: str = Field(..., min_length=2, max_length=64, examples=["EXPORT_DOCX"])
    status: str = Field("SUCCESS", min_length=2, max_length=32, examples=["SUCCESS", "FAILED"])
    target_entity: Optional[str] = Field(None, max_length=64, examples=["report"])
    target_id: Optional[str] = Field(None, max_length=128, examples=["33"])
    details: Optional[str] = Field(None, max_length=500, examples=["Exported DOCX output table for test_10.xlsx"])


@router.get("", summary="List User Activity Logs")
def list_user_activity_logs(
    action_type: Optional[str] = Query(None, description="Optional filter by action_type (e.g. UPLOAD_FILE, DELETE_BATCH, LOGIN)"),
    status: Optional[str] = Query(None, description="Optional filter by status: SUCCESS, FAILED, or DENIED"),
    limit: int = Query(200, ge=1, le=1000, description="Maximum log entries to return"),
    current_user: dict = Depends(get_current_user),
):
    """Return UI and API user activity logs (all users for Admin, own actions for Employee)."""
    is_admin = current_user.get("role") == "admin"
    df = fetch_user_activity_logs(user_email=current_user["email"], is_admin=is_admin, limit=limit)
    if df.empty:
        return []
    if action_type:
        df = df[df["action_type"].astype(str).str.upper() == action_type.strip().upper()]
    if status:
        df = df[df["status"].astype(str).str.upper() == status.strip().upper()]
    out = []
    for _, r in df.iterrows():
        ts = r["created_at"]
        out.append({
            "log_id": int(r["log_id"]),
            "user_email": r["user_email"],
            "user_role": None if pd.isna(r["user_role"]) else r["user_role"],
            "action_type": r["action_type"],
            "status": "SUCCESS" if pd.isna(r.get("status")) else r["status"],
            "source": "API" if pd.isna(r.get("source")) else r["source"],
            "target_entity": None if pd.isna(r["target_entity"]) else r["target_entity"],
            "target_id": None if pd.isna(r["target_id"]) else r["target_id"],
            "details": None if pd.isna(r["details"]) else r["details"],
            "created_at": ts.isoformat() if pd.notna(ts) and hasattr(ts, "isoformat") else None,
        })
    return out


@router.post("/event", summary="Record a UI User Action Event")
def record_ui_event(
    payload: UIEventLogRequest,
    current_user: dict = Depends(get_current_user),
):
    """Record a client-side UI interaction (such as CSV/DOCX report export or client-side validation error) in user_activity_logs."""
    log_id = log_user_activity(
        user_email=current_user["email"],
        action_type=payload.action_type,
        user_role=current_user.get("role"),
        target_entity=payload.target_entity,
        target_id=payload.target_id,
        details=payload.details,
        status=payload.status,
        source="UI",
    )
    return {"logged": log_id is not None, "log_id": log_id}
