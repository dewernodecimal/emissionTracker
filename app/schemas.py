"""Centralized Pydantic Schemas (DTOs) for FastAPI Request & Response Validation."""
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class SignUpRequest(BaseModel):
    full_name: str = Field(..., examples=["Rohan Mehta"])
    email: str = Field(..., examples=["rohan.mehta@gmail.com"])
    password: str = Field(..., min_length=6, examples=["secret123"])
    department: str = Field("", examples=["Sustainability"])


class LoginRequest(BaseModel):
    email: str = Field(..., examples=["rohan.mehta@gmail.com"])
    password: str = Field(..., examples=["secret123"])


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    full_name: str
    email: str
    department: Optional[str] = None
    role: str
    jti: Optional[str] = None
    exp: Optional[int] = None


class TokenResponse(BaseModel):
    message: str
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    user: UserOut


class UpdateFactorRequest(BaseModel):
    co2e_factor: float = Field(..., ge=0.0, description="Updated CO2e conversion factor (kg CO2e per unit)")
    reason: str = Field("", description="Audit justification for updating this emission factor")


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
