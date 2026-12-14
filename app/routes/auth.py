from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.routes.deps import get_current_user
from app.services.auth_service import authenticate_user, create_access_token, register_user

router = APIRouter(prefix="/auth", tags=["1. Authentication"])


class SignUpRequest(BaseModel):
    full_name: str = Field(..., examples=["Rohan Mehta"])
    email: str = Field(..., examples=["rohan.mehta@gmail.com"])
    password: str = Field(..., min_length=6, examples=["secret123"])
    department: str = Field("", examples=["Sustainability"])


class LoginRequest(BaseModel):
    email: str = Field(..., examples=["rohan.mehta@gmail.com"])
    password: str = Field(..., examples=["secret123"])


@router.post("/signup", summary="Register Employee Account")
def signup(payload: SignUpRequest):
    """Create a new employee user in PostgreSQL and return a 30-minute JWT Bearer token."""
    ok, result = register_user(payload.full_name, payload.email, payload.password, payload.department)
    if not ok:
        raise HTTPException(status_code=400, detail=result)
    token = create_access_token(result)
    return {
        "message": "Account created successfully",
        "access_token": token,
        "token_type": "bearer",
        "expires_in_minutes": 30,
        "user": result,
    }


@router.post("/login", summary="Authenticate & Issue JWT Token")
def login(payload: LoginRequest):
    """Verify credentials against PostgreSQL and return a 30-minute JWT Bearer access_token."""
    ok, result = authenticate_user(payload.email, payload.password)
    if not ok:
        raise HTTPException(status_code=401, detail=result)
    token = create_access_token(result)
    return {
        "message": "Login successful",
        "access_token": token,
        "token_type": "bearer",
        "expires_in_minutes": 30,
        "user": result,
    }


@router.get("/me", summary="Get Current Authenticated User")
def get_me(current_user: dict = Depends(get_current_user)):
    """Return the user profile and role decoded from the active JWT Bearer token."""
    return {"authenticated": True, "user": current_user}
