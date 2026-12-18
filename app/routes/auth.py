from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from app.routes.deps import bearer_scheme, get_current_user
from app.schemas import LoginRequest, SignUpRequest, TokenResponse
from app.services.auth_service import (
    authenticate_user,
    create_access_token,
    register_user,
    revoke_access_token,
)
from app.services.db_service import log_user_activity

router = APIRouter(prefix="/auth", tags=["1. Authentication"])


@router.post("/signup", response_model=TokenResponse, summary="Register Employee Account")
def signup(payload: SignUpRequest):
    """Create a new employee user in PostgreSQL and return a 30-minute JWT Bearer token."""
    ok, result = register_user(payload.full_name, payload.email, payload.password, payload.department)
    if not ok:
        log_user_activity(
            user_email=payload.email,
            action_type="SIGNUP_FAILED",
            user_role="employee",
            target_entity="user",
            target_id=payload.email,
            details=str(result),
            status="FAILED",
            source="API",
        )
        raise HTTPException(status_code=400, detail=result)
    token = create_access_token(result)
    log_user_activity(
        user_email=result["email"],
        action_type="SIGNUP",
        user_role=result.get("role", "employee"),
        target_entity="user",
        target_id=str(result["user_id"]),
        details=f"Registered account ({result.get('department') or 'General'})",
    )
    return {
        "message": "Account created successfully",
        "access_token": token,
        "token_type": "bearer",
        "expires_in_minutes": 30,
        "user": result,
    }


@router.post("/login", response_model=TokenResponse, summary="Authenticate & Issue JWT Token")
def login(payload: LoginRequest):
    """Verify credentials against PostgreSQL and return a 30-minute JWT Bearer access_token."""
    ok, result = authenticate_user(payload.email, payload.password)
    if not ok:
        log_user_activity(
            user_email=payload.email,
            action_type="LOGIN_FAILED",
            user_role=None,
            target_entity="user",
            target_id=payload.email,
            details=str(result),
            status="FAILED",
            source="API",
        )
        raise HTTPException(status_code=401, detail=result)
    token = create_access_token(result)
    log_user_activity(
        user_email=result["email"],
        action_type="LOGIN",
        user_role=result.get("role", "employee"),
        target_entity="user",
        target_id=str(result["user_id"]),
        details="Signed in to Scope 3 ESG Platform",
    )
    return {
        "message": "Login successful",
        "access_token": token,
        "token_type": "bearer",
        "expires_in_minutes": 30,
        "user": result,
    }


@router.get("/me", summary="Validate JWT & Get Current Authenticated User")
def get_me(current_user: dict = Depends(get_current_user)):
    """Validate the Bearer JWT signature, expiry, revocation status, and DB user record."""
    return {"authenticated": True, "user": current_user}


@router.post("/logout", summary="Revoke Active JWT Token")
def logout(
    creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    current_user: dict = Depends(get_current_user),
):
    """Revoke the caller's active JWT Bearer token so it can no longer be used on any page or endpoint."""
    if creds and creds.credentials:
        revoke_access_token(creds.credentials)
    log_user_activity(
        user_email=current_user["email"],
        action_type="LOGOUT",
        user_role=current_user.get("role"),
        target_entity="user",
        target_id=str(current_user.get("user_id") or ""),
        details="Signed out and revoked active JWT session",
    )
    return {"message": "Logged out and JWT token revoked", "email": current_user["email"]}
