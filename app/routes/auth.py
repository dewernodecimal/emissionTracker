from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.services.auth_service import register_user, authenticate_user, create_access_token

router = APIRouter(tags=["Authentication"])


class SignUpRequest(BaseModel):
    full_name: str
    email: str
    password: str
    department: str = ""


class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/signup", summary="Create User Account")
def signup(payload: SignUpRequest):
    """Register a new employee user in PostgreSQL and return a 30-min JWT token."""
    ok, result = register_user(payload.full_name, payload.email, payload.password, payload.department)
    if not ok:
        raise HTTPException(status_code=400, detail=result)
    token = create_access_token(result)
    return {"message": "Account created successfully", "access_token": token, "token_type": "bearer", "user": result}


@router.post("/login", summary="User Login")
def login(payload: LoginRequest):
    """Verify user credentials against PostgreSQL and return a 30-min JWT token."""
    ok, result = authenticate_user(payload.email, payload.password)
    if not ok:
        raise HTTPException(status_code=401, detail=result)
    token = create_access_token(result)
    return {"message": "Login successful", "access_token": token, "token_type": "bearer", "user": result}
