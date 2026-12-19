from typing import Optional
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from app.config import APP_ENV, JWT_EXPIRE_MINUTES, SMTP_HOST, TRUST_PROXY_HEADERS
from app.routes.deps import bearer_scheme, get_current_user
from app.schemas import (
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    ResendVerificationRequest,
    SignUpRequest,
    TokenResponse,
    VerifyEmailRequest,
)
from app.services.auth_service import (
    authenticate_user,
    check_login_rate_limit,
    check_signup_rate_limit,
    create_access_token,
    create_refresh_session,
    record_failed_login,
    record_signup_attempt,
    register_user,
    resend_verification_code,
    revoke_access_token,
    revoke_refresh_session,
    rotate_refresh_session,
    verify_email_code,
)
from app.services.db_service import log_user_activity

router = APIRouter(prefix="/auth", tags=["1. Authentication"])


def _client_ip(request: Request) -> str:
    if TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "local"


def _client_source(request: Request) -> str:
    src = (request.headers.get("x-client-source") or "API").strip().upper()
    return "UI" if src == "UI" else "API"


@router.post("/signup", response_model=TokenResponse, summary="Register Employee Account (With Email Verification & Rate Limit)")
def signup(payload: SignUpRequest, request: Request):
    """Create a new employee account (rate-limited) and send a 6-digit email verification code."""
    src = _client_source(request)
    ip = _client_ip(request)
    allowed, limit_msg = check_signup_rate_limit(ip)
    if not allowed:
        log_user_activity(
            user_email=payload.email,
            action_type="SIGNUP_RATE_LIMITED",
            user_role="employee",
            target_entity="user",
            target_id=payload.email,
            details=limit_msg,
            status="DENIED",
            source=src,
        )
        raise HTTPException(status_code=429, detail=limit_msg)

    record_signup_attempt(ip)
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
            source=src,
        )
        raise HTTPException(status_code=400, detail=result)

    if not result.get("email_verified", False):
        code = result.pop("_verification_code", None)
        sent_smtp = result.pop("_sent_via_smtp", False)
        log_user_activity(
            user_email=result["email"],
            action_type="SIGNUP_PENDING_VERIFICATION",
            user_role=result.get("role", "employee"),
            target_entity="user",
            target_id=str(result["user_id"]),
            details=f"Created unverified account ({'SMTP sent' if sent_smtp else 'local verification'})",
            source=src,
        )
        return {
            "message": (
                "Verification code sent to your email. Verify to activate your account."
                if sent_smtp
                else "Account created. Enter the 6-digit verification code to activate your account."
            ),
            "verification_required": True,
            "email": result["email"],
            "expires_in_minutes": JWT_EXPIRE_MINUTES,
            "dev_verification_code": code if (not sent_smtp and APP_ENV != "production" and not SMTP_HOST) else None,
        }

    token = create_access_token(result)
    refresh = create_refresh_session(result)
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
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in_minutes": JWT_EXPIRE_MINUTES,
        "user": result,
    }


@router.post("/verify-email", response_model=TokenResponse, summary="Verify 6-Digit Email Code & Issue JWT")
def verify_signup_email(payload: VerifyEmailRequest):
    """Verify a newly registered user's 6-digit email verification code and issue access + refresh tokens."""
    ok, result = verify_email_code(payload.email, payload.code)
    if not ok:
        log_user_activity(
            user_email=payload.email,
            action_type="EMAIL_VERIFY_FAILED",
            user_role="employee",
            target_entity="user",
            target_id=payload.email,
            details=str(result),
            status="FAILED",
        )
        raise HTTPException(status_code=400, detail=result)

    access = create_access_token(result)
    refresh = create_refresh_session(result)
    log_user_activity(
        user_email=result["email"],
        action_type="EMAIL_VERIFIED",
        user_role=result.get("role", "employee"),
        target_entity="user",
        target_id=str(result["user_id"]),
        details="Verified email address and activated account",
    )
    return {
        "message": "Email verified successfully",
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in_minutes": JWT_EXPIRE_MINUTES,
        "user": result,
    }


@router.post("/resend-verification", summary="Resend 6-Digit Email Verification Code")
def resend_email_code(payload: ResendVerificationRequest, request: Request):
    ip = _client_ip(request)
    allowed, limit_msg = check_signup_rate_limit(ip)
    if not allowed:
        raise HTTPException(status_code=429, detail=limit_msg)
    record_signup_attempt(ip)

    ok, res = resend_verification_code(payload.email)
    if not ok:
        raise HTTPException(status_code=400, detail=res)
    sent_smtp = res["sent_via_smtp"]
    return {
        "message": "A new 6-digit verification code has been issued.",
        "email": payload.email.strip().lower(),
        "dev_verification_code": res["code"] if (not sent_smtp and APP_ENV != "production" and not SMTP_HOST) else None,
    }


@router.post("/login", response_model=TokenResponse, summary="Authenticate & Issue Access + Refresh Tokens")
def login(payload: LoginRequest, request: Request):
    """Verify credentials (rate-limited, bcrypt) and return a 30-min access JWT + 8-hour encrypted refresh token."""
    src = _client_source(request)
    ip = _client_ip(request)
    allowed, limit_msg = check_login_rate_limit(payload.email, ip)
    if not allowed:
        log_user_activity(
            user_email=payload.email,
            action_type="LOGIN_RATE_LIMITED",
            target_entity="user",
            target_id=payload.email,
            details=limit_msg,
            status="DENIED",
            source=src,
        )
        raise HTTPException(status_code=429, detail=limit_msg)

    ok, result = authenticate_user(payload.email, payload.password)
    if not ok:
        record_failed_login(payload.email, ip)
        log_user_activity(
            user_email=payload.email,
            action_type="LOGIN_FAILED",
            user_role=None,
            target_entity="user",
            target_id=payload.email,
            details=str(result),
            status="FAILED",
            source=src,
        )
        raise HTTPException(status_code=401, detail=result)

    token = create_access_token(result)
    refresh = create_refresh_session(result)
    log_user_activity(
        user_email=result["email"],
        action_type="LOGIN",
        user_role=result.get("role", "employee"),
        target_entity="user",
        target_id=str(result["user_id"]),
        details="Signed in to Scope 3 ESG Platform",
        source=src,
    )
    return {
        "message": "Login successful",
        "access_token": token,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in_minutes": JWT_EXPIRE_MINUTES,
        "user": result,
    }


@router.post("/refresh", response_model=TokenResponse, summary="Rotate Refresh Token & Extend Session Without Interruption")
def refresh_access_token(payload: RefreshTokenRequest):
    """Exchange a valid refresh_token for a new 30-minute access_token and rotated refresh_token."""
    ok, result = rotate_refresh_session(payload.refresh_token)
    if not ok:
        raise HTTPException(status_code=401, detail=result)
    return {
        "message": "Session refreshed",
        "access_token": result["access_token"],
        "refresh_token": result["refresh_token"],
        "token_type": "bearer",
        "expires_in_minutes": JWT_EXPIRE_MINUTES,
        "user": result["user"],
    }


@router.get("/me", summary="Validate JWT & Get Current Authenticated User")
def get_me(current_user: dict = Depends(get_current_user)):
    """Validate the Bearer JWT signature, expiry, revocation status, and DB user record."""
    return {"authenticated": True, "user": current_user}


@router.post("/logout", summary="Revoke Active JWT & Refresh Session")
def logout(
    payload: Optional[LogoutRequest] = Body(default=None),
    creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    current_user: dict = Depends(get_current_user),
):
    """Revoke both the caller's active JWT Bearer token and encrypted refresh session."""
    if creds and creds.credentials:
        revoke_access_token(creds.credentials)
    if payload and payload.refresh_token:
        revoke_refresh_session(payload.refresh_token)
    log_user_activity(
        user_email=current_user["email"],
        action_type="LOGOUT",
        user_role=current_user.get("role"),
        target_entity="user",
        target_id=str(current_user.get("user_id") or ""),
        details="Signed out and revoked active JWT & refresh session",
    )
    return {"message": "Logged out and session revoked", "email": current_user["email"]}
