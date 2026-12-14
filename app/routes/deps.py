from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.services.auth_service import verify_access_token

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
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges are required to access or modify emission factors.",
        )
    return current_user
