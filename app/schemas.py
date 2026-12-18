"""Centralized Pydantic Schemas (DTOs) for FastAPI Request & Response Validation."""
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class SignUpRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120, examples=["Rohan Mehta"])
    email: str = Field(..., max_length=200, examples=["rohan.mehta@gmail.com"])
    password: str = Field(..., min_length=8, max_length=128, examples=["StrongPass!2026"])
    department: str = Field("", max_length=120, examples=["Sustainability"])


class LoginRequest(BaseModel):
    email: str = Field(..., max_length=200, examples=["rohan.mehta@gmail.com"])
    password: str = Field(..., max_length=128, examples=["StrongPass!2026"])


class VerifyEmailRequest(BaseModel):
    email: str = Field(..., max_length=200, examples=["rohan.mehta@gmail.com"])
    code: str = Field(..., min_length=6, max_length=6, examples=["482915"])


class ResendVerificationRequest(BaseModel):
    email: str = Field(..., max_length=200, examples=["rohan.mehta@gmail.com"])


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=16, max_length=512)


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = Field(None, max_length=512)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    full_name: str
    email: str
    department: Optional[str] = None
    role: str
    email_verified: bool = True
    jti: Optional[str] = None
    exp: Optional[int] = None


class TokenResponse(BaseModel):
    message: str
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in_minutes: int = 30
    verification_required: bool = False
    email: Optional[str] = None
    dev_verification_code: Optional[str] = None
    user: Optional[UserOut] = None


class UpdateFactorRequest(BaseModel):
    co2e_factor: float = Field(..., ge=0.0, description="Updated CO2e conversion factor (kg CO2e per unit)")
    reason: str = Field("", max_length=500, description="Audit justification for updating this emission factor")


class EmissionFactorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    factor_id: int
    source: str
    source_name: str
    version_year: Optional[int] = None
    source_url: Optional[str] = None
    url: Optional[str] = None
    scope_category: int
    category_name: str
    activity_type: str
    unit: str
    co2e_factor: float


class ResolveReviewRequest(BaseModel):
    factor_id: int = Field(..., description="Target emission_factors.factor_id to assign")
    standard_value: float = Field(..., ge=0.0, description="Standardized numeric activity value in the factor's unit")
