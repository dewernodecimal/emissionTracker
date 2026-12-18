"""SQLAlchemy 2.0 ORM Models for the Scope 3 ESG Carbon Platform.

Single source of truth for all PostgreSQL tables:
 1. users                      — Employee & Administrator accounts (with email_verified)
 2. email_verification_tokens  — Hashed 6-digit signup verification codes with expiry
 3. auth_rate_limits           — Distributed sliding-window login/signup rate-limit ledger
 4. user_sessions              — Encrypted & hashed refresh sessions (never plaintext tokens)
 5. revoked_tokens             — Blacklisted JWT jti values on Sign Out / rotation
 6. data_sources               — Official EPA GHG Hub, UK DEFRA & EPA WARM factor repositories
 7. emission_factors           — Seeded Scope 3 Cat 5/6/7 emission conversion factors
 8. factor_change_logs         — Governance audit log of Admin factor updates + recalculated row count
 9. upload_batches             — Uploaded file metadata, SHA-256 fingerprint, category & confidence
10. standardized_activities    — Normalized activity records, converted units, math basis & review flags
11. calculated_emissions       — Calculated CO2e (kg & metric tonnes) linked to factor_id
12. calculated_outcomes        — Flattened UI-ready outcomes table
13. user_activity_logs         — Chronological audit log of UI/API actions, errors, and denied access
14. schema_migrations          — Applied database migration version & checksum ledger
"""
from datetime import date, datetime, timezone


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Declarative base class for all ORM models."""


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"

    version: Mapped[str] = mapped_column(Text, primary_key=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    checksum: Mapped[str] = mapped_column(Text, nullable=False)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )


class User(Base):
    __tablename__ = "users"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    department: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    role: Mapped[str] = mapped_column(Text, nullable=False, default="employee", server_default="employee")
    email_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )


class EmailVerificationToken(Base):
    __tablename__ = "email_verification_tokens"
    __table_args__ = (
        Index("idx_email_verif_email", "email"),
    )

    token_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    code_hash: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    consumed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )


class AuthRateLimitEvent(Base):
    __tablename__ = "auth_rate_limits"
    __table_args__ = (
        Index("idx_rate_limits_lookup", "identifier", "action", "created_at"),
    )

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    identifier: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )


class UserSession(Base):
    """Stores SHA-256 hashed refresh session handles and Fernet-encrypted session metadata (never raw JWTs)."""
    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("idx_user_sessions_expires", "expires_at"),
    )

    session_id: Mapped[str] = mapped_column(Text, primary_key=True)  # SHA-256 hash of opaque refresh handle
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=True
    )
    encrypted_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )


class RevokedToken(Base):
    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(Text, primary_key=True)
    revoked_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )


class DataSource(Base):
    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    version_year: Mapped[int] = mapped_column(Integer, nullable=False)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_synced: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )

    emission_factors: Mapped[list["EmissionFactor"]] = relationship(
        "EmissionFactor", back_populates="source", cascade="all, delete-orphan"
    )


class EmissionFactor(Base):
    __tablename__ = "emission_factors"
    __table_args__ = (
        UniqueConstraint("scope_category", "activity_type", "unit", name="uq_factor_scope_activity_unit"),
        CheckConstraint("scope_category IN (5, 6, 7)", name="ck_emission_factors_scope_category"),
        Index("idx_factors_lookup", "scope_category", "activity_type"),
    )

    factor_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False
    )
    scope_category: Mapped[int] = mapped_column(Integer, nullable=False)
    category_name: Mapped[str] = mapped_column(Text, nullable=False)
    activity_type: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str] = mapped_column(Text, nullable=False)
    co2e_factor: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)

    source: Mapped["DataSource"] = relationship("DataSource", back_populates="emission_factors")
    calculated_emissions: Mapped[list["CalculatedEmission"]] = relationship(
        "CalculatedEmission", back_populates="factor"
    )
    change_logs: Mapped[list["FactorChangeLog"]] = relationship(
        "FactorChangeLog", back_populates="factor"
    )


class UploadBatch(Base):
    __tablename__ = "upload_batches"
    __table_args__ = (
        Index("idx_batches_sha256", "file_hash_sha256"),
        Index("idx_batches_user", "ingested_by_user"),
    )

    batch_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    upload_timestamp: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )
    total_records: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    file_size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    file_hash_sha256: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    raw_columns: Mapped[Optional[list | dict]] = mapped_column(JSONB, nullable=True)
    ingested_by_user: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    detected_category: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    confidence_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    decided_by: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    activities: Mapped[list["StandardizedActivity"]] = relationship(
        "StandardizedActivity", back_populates="batch", cascade="all, delete-orphan"
    )


class StandardizedActivity(Base):
    __tablename__ = "standardized_activities"
    __table_args__ = (
        CheckConstraint(
            "detected_category IS NULL OR detected_category IN (5, 6, 7)",
            name="ck_activities_detected_category",
        ),
        CheckConstraint(
            "confidence_score >= 0.0 AND confidence_score <= 1.0",
            name="ck_activities_confidence_score",
        ),
        Index("idx_activities_batch", "batch_id"),
        Index("idx_activities_type", "activity_type"),
        Index("idx_activities_status", "status"),
    )

    activity_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("upload_batches.batch_id", ondelete="CASCADE"), nullable=False
    )
    detected_category: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    confidence_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(Text, default="calculated", server_default="calculated")
    activity_type: Mapped[str] = mapped_column(Text, nullable=False)
    date_occurred: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    department: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    employee_or_entity: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    raw_payload: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    original_unit: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    standard_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 4), nullable=True)
    standard_unit: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    math_column: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    calculation_formula: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sent_to_gemini: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    review_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    batch: Mapped["UploadBatch"] = relationship("UploadBatch", back_populates="activities")
    calculated_emission: Mapped[Optional["CalculatedEmission"]] = relationship(
        "CalculatedEmission", back_populates="activity", uselist=False, cascade="all, delete-orphan"
    )
    calculated_outcome: Mapped[Optional["CalculatedOutcome"]] = relationship(
        "CalculatedOutcome", back_populates="activity", uselist=False, cascade="all, delete-orphan"
    )


class CalculatedEmission(Base):
    __tablename__ = "calculated_emissions"
    __table_args__ = (
        Index("idx_emissions_factor", "factor_id"),
    )

    calc_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    activity_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("standardized_activities.activity_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    factor_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("emission_factors.factor_id"), nullable=False
    )
    total_co2e_kg: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    total_co2e_tonnes: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )

    activity: Mapped["StandardizedActivity"] = relationship(
        "StandardizedActivity", back_populates="calculated_emission"
    )
    factor: Mapped["EmissionFactor"] = relationship(
        "EmissionFactor", back_populates="calculated_emissions"
    )


class FactorChangeLog(Base):
    __tablename__ = "factor_change_logs"

    log_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    factor_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("emission_factors.factor_id"), nullable=False
    )
    activity_type: Mapped[str] = mapped_column(Text, nullable=False)
    old_factor: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    new_factor: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    recalculated_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    changed_by: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )

    factor: Mapped["EmissionFactor"] = relationship("EmissionFactor", back_populates="change_logs")


class CalculatedOutcome(Base):
    """Flattened, UI-ready final outcomes table combining standardized activity, unit conversion, factor, formula, and CO2e."""
    __tablename__ = "calculated_outcomes"
    __table_args__ = (
        Index("idx_outcomes_batch", "batch_id"),
        Index("idx_outcomes_user", "ingested_by_user"),
        Index("idx_outcomes_status", "status"),
    )

    outcome_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    activity_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("standardized_activities.activity_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("upload_batches.batch_id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ingested_by_user: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    scope_category: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="calculated", server_default="calculated")
    raw_activity: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    activity_type: Mapped[str] = mapped_column(Text, nullable=False)
    math_column: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    original_unit: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    standard_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 4), nullable=True)
    standard_unit: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    factor_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("emission_factors.factor_id"), nullable=True
    )
    co2e_factor: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6), nullable=True)
    factor_unit: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    factor_used: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    calculation_formula: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    total_co2e_kg: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 4), nullable=True)
    total_co2e_tonnes: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 6), nullable=True)
    sent_to_gemini: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    uncalculated_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    date_occurred: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    department: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    employee_or_entity: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )

    activity: Mapped["StandardizedActivity"] = relationship(
        "StandardizedActivity", back_populates="calculated_outcome"
    )


class UserActivityLog(Base):
    """Audit log of all user actions performed on the UI and API (logins, signups, uploads, updates, deletes, exports, errors)."""
    __tablename__ = "user_activity_logs"
    __table_args__ = (
        Index("idx_user_logs_email", "user_email"),
        Index("idx_user_logs_action", "action_type"),
        Index("idx_user_logs_status", "status"),
    )

    log_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_email: Mapped[str] = mapped_column(Text, nullable=False)
    user_role: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    action_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="SUCCESS", server_default="SUCCESS")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="API", server_default="API")
    target_entity: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    target_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow_naive, server_default=func.current_timestamp()
    )
