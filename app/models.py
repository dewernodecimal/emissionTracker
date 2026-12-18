"""SQLAlchemy 2.0 Declarative ORM Models for the Scope 3 Carbon Emission Tracker.

Single source of truth for all PostgreSQL tables, primary/foreign keys,
check constraints, JSONB payloads, relationships, and lookup indexes.
On a fresh clone, `Base.metadata.create_all(bind=engine)` automatically builds
the entire schema without requiring manual SQL scripts.
"""
from datetime import date, datetime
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
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Declarative base class for all PostgreSQL ORM models."""


class DataSource(Base):
    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_name: Mapped[str] = mapped_column(Text, nullable=False)
    version_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    emission_factors: Mapped[list["EmissionFactor"]] = relationship(
        "EmissionFactor", back_populates="source"
    )


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("idx_users_email", "email"),
    )

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    department: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    role: Mapped[str] = mapped_column(Text, default="employee", server_default="employee")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, server_default=func.current_timestamp()
    )


class EmissionFactor(Base):
    __tablename__ = "emission_factors"
    __table_args__ = (
        CheckConstraint("scope_category IN (5, 6, 7)", name="ck_emission_factors_scope_category"),
        Index("idx_factors_lookup", "scope_category", "activity_type"),
    )

    factor_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id"), nullable=False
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

    batch_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    upload_timestamp: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, server_default=func.current_timestamp()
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
        CheckConstraint("detected_category IN (5, 6, 7)", name="ck_activities_detected_category"),
        CheckConstraint(
            "confidence_score >= 0.0 AND confidence_score <= 1.0",
            name="ck_activities_confidence_score",
        ),
        Index("idx_activities_batch", "batch_id"),
        Index("idx_activities_type", "activity_type"),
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
        DateTime, default=datetime.utcnow, server_default=func.current_timestamp()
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
    changed_by: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, server_default=func.current_timestamp()
    )

    factor: Mapped["EmissionFactor"] = relationship("EmissionFactor", back_populates="change_logs")


class UserSession(Base):
    __tablename__ = "user_sessions"

    session_id: Mapped[str] = mapped_column(Text, primary_key=True)
    jwt_token: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, server_default=func.current_timestamp()
    )


class RevokedToken(Base):
    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(Text, primary_key=True)
    revoked_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, server_default=func.current_timestamp()
    )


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
        DateTime, default=datetime.utcnow, server_default=func.current_timestamp()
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
        DateTime, default=datetime.utcnow, server_default=func.current_timestamp()
    )
