from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dollar_weight: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    region: Mapped[str] = mapped_column(String(64), nullable=False)
    season: Mapped[str] = mapped_column(String(64), nullable=False)
    weather: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(64), nullable=False)
    latest_billing_cycle_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    latest_total_bill_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    latest_has_churned: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_payload: Mapped[dict] = mapped_column(JSON, nullable=False)


class BillingCycle(Base):
    __tablename__ = "billing_cycles"
    __table_args__ = (UniqueConstraint("customer_id", "source_row_number"),)

    source_row_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("customers.customer_id", ondelete="CASCADE"), nullable=False
    )
    billing_cycle_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    total_bill_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    has_churned: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_payload: Mapped[dict] = mapped_column(JSON, nullable=False)


class QoeLocation(Base):
    __tablename__ = "qoe_locations"

    source_row_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    qoe_score: Mapped[float] = mapped_column(Float, nullable=False)
    season: Mapped[str] = mapped_column(String(64), nullable=False)
    weather: Mapped[str] = mapped_column(String(64), nullable=False)
    source_payload: Mapped[dict] = mapped_column(JSON, nullable=False)


class TelcoTransaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (UniqueConstraint("customer_id", "transaction_id"),)

    transaction_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_row_number: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("customers.customer_id", ondelete="CASCADE"), nullable=False
    )
    call_duration: Mapped[float] = mapped_column(Float, nullable=False)
    data_usage: Mapped[float] = mapped_column(Float, nullable=False)
    sms_count: Mapped[int] = mapped_column(Integer, nullable=False)
    roaming_indicator: Mapped[bool] = mapped_column(Boolean, nullable=False)
    mobile_wallet_use: Mapped[bool] = mapped_column(Boolean, nullable=False)
    plan_type: Mapped[str] = mapped_column(String(64), nullable=False)
    cost: Mapped[float] = mapped_column(Float, nullable=False)
    cellular_location_distance: Mapped[float] = mapped_column(Float, nullable=False)
    personal_pin_used: Mapped[bool] = mapped_column(Boolean, nullable=False)
    avg_call_duration: Mapped[float] = mapped_column(Float, nullable=False)
    avg_data_usage: Mapped[float] = mapped_column(Float, nullable=False)
    avg_cost: Mapped[float] = mapped_column(Float, nullable=False)
    fraud: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_payload: Mapped[dict] = mapped_column(JSON, nullable=False)


class SeedRun(Base):
    __tablename__ = "seed_runs"

    run_key: Mapped[str] = mapped_column(Text, primary_key=True)
    profile: Mapped[str] = mapped_column(String(16), nullable=False)
    random_seed: Mapped[int] = mapped_column(Integer, nullable=False)
    qoe_churn_coupling: Mapped[float] = mapped_column(Float, nullable=False)
    customer_count: Mapped[int] = mapped_column(Integer, nullable=False)
    billing_cycle_count: Mapped[int] = mapped_column(Integer, nullable=False)
    qoe_location_count: Mapped[int] = mapped_column(Integer, nullable=False)
    transaction_count: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScoringRun(Base):
    __tablename__ = "scoring_runs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    customer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    transaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    churn_prediction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fraud_prediction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    qoe_prediction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fraud_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)


class ChurnResult(Base):
    __tablename__ = "churn_results"
    __table_args__ = (UniqueConstraint("run_id", "customer_id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("scoring_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("customers.customer_id", ondelete="CASCADE"), nullable=False
    )
    churn_label: Mapped[str] = mapped_column(String(32), nullable=False)
    probability: Mapped[float] = mapped_column(Float, nullable=False)


class FraudResult(Base):
    __tablename__ = "fraud_results"
    __table_args__ = (UniqueConstraint("run_id", "transaction_id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("scoring_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    transaction_id: Mapped[str] = mapped_column(String(32), nullable=False)
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("customers.customer_id", ondelete="CASCADE"), nullable=False
    )
    fraud_label: Mapped[str] = mapped_column(String(32), nullable=False)
    probability: Mapped[float] = mapped_column(Float, nullable=False)


class QoeResult(Base):
    __tablename__ = "qoe_results"
    __table_args__ = (UniqueConstraint("run_id", "customer_id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("scoring_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("customers.customer_id", ondelete="CASCADE"), nullable=False
    )
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    qoe_score: Mapped[float] = mapped_column(Float, nullable=False)
