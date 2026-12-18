from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.services.auth_service import verify_access_token
from app.services.db_service import log_user_activity

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(creds: HTTPAuthorizationCredentials = Depends(bearer_scheme)) -> dict:
    """Validate Authorization: Bearer <jwt> header and return the authenticated user dict."""
    if creds is None or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Log in via POST /login and click Authorize with your access_token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = verify_access_token(creds.credentials)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired JWT token. Please log in again via POST /login.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_admin(current_user: dict = Depends(get_current_user)) -> dict:
    """Restrict endpoint access strictly to Administrator accounts."""
    if current_user.get("role") != "admin":
        log_user_activity(
            user_email=current_user.get("email", "anonymous"),
            action_type="ACCESS_DENIED",
            user_role=current_user.get("role"),
            target_entity="admin_resource",
            target_id=None,
            details="Non-admin user attempted an administrator-only action",
            status="DENIED",
            source="API",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges are required to access or modify emission factors.",
        )
    return current_user
