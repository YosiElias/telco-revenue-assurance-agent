"""SQLAlchemy 2 ORM models for the entire application schema.

One shared ``Base`` carries the metadata every table is declared against —
Alembic's ``target_metadata`` (see ``alembic/env.py``) and the autogenerate
drift check in ``tests/test_schema_parity.py`` both compare against it, so a
second ``Base`` anywhere would silently empty the diff.

Column names are the schema's names verbatim (``contracts/schema.sql``):
dataset-derived columns keep their source-experiment names (quoted,
mixed case: ``"CustomerID"``, ``"Plan_Type"``), quickstart-added columns are
snake_case. ORM classes are package-private — they never appear in the public
API (``src/data/__init__.py`` re-exports records and the service only).

The ``id`` columns use ``BigInteger().with_variant(Integer, "sqlite")`` so the
same chain runs on PostgreSQL (``BIGINT GENERATED ALWAYS AS IDENTITY``) and on
the sqlite test database (``INTEGER PRIMARY KEY``, sqlite's rowid alias). The
UUID primary keys carry both a client-side default (so inserts never depend on
``gen_random_uuid()`` being available, e.g. on sqlite) and the schema's
server-side default (kept for non-ORM writers such as the seed Job).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy import BigInteger, Identity, Integer, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Single metadata root for the whole application schema."""


def _surrogate_key() -> Mapped[int]:
    """BIGINT identity primary key (INTEGER rowid alias on sqlite)."""
    return mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        Identity(always=True),
        primary_key=True,
    )


def _uuid_key() -> Mapped[uuid.UUID]:
    """UUID primary key: client-generated, server default gen_random_uuid()."""
    return mapped_column(
        sa.Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=sa.text("gen_random_uuid()"),
    )


def _timestamp(default_now: bool = True) -> Mapped[datetime]:
    """Timezone-aware timestamp; ``now()`` server default matches schema.sql."""
    return mapped_column(
        sa.DateTime(timezone=True),
        server_default=sa.func.now() if default_now else None,
    )


class Customer(Base):
    """Churn-dataset billing-cycle rows plus generator-assigned attributes.

    Billing-cycle grain, not customer grain: a CustomerID appears once per
    cycle. Per-customer attributes (latitude, region, plan_type,
    dollar_weight, ...) are constant per CustomerID by generator invariant.
    """

    __tablename__ = "customers"

    id: Mapped[int] = _surrogate_key()
    CustomerID: Mapped[str] = mapped_column(Text)
    BillingCycleStart: Mapped[date] = mapped_column(sa.Date)
    BillingCycleEnd: Mapped[date] = mapped_column(sa.Date)
    PaymentDueDate: Mapped[date] = mapped_column(sa.Date)
    LastInteractionDate: Mapped[date] = mapped_column(sa.Date)
    PaymentStatus: Mapped[str] = mapped_column(Text)
    PrimaryIssueType: Mapped[str] = mapped_column(Text)
    SupportChannel: Mapped[str] = mapped_column(Text)
    TotalBillAmount: Mapped[float] = mapped_column(sa.Double)
    Churn: Mapped[int] = mapped_column(sa.SmallInteger, sa.CheckConstraint('"Churn" IN (0, 1)'))
    latitude: Mapped[float] = mapped_column(sa.Double)
    longitude: Mapped[float] = mapped_column(sa.Double)
    region: Mapped[str] = mapped_column(Text)
    season: Mapped[str] = mapped_column(Text)
    weather: Mapped[str] = mapped_column(Text)
    plan_type: Mapped[str] = mapped_column(Text)
    dollar_weight: Mapped[float] = mapped_column(sa.Double)
    # The churn model's remaining trained-on features (schema revision 002):
    # ML-consumed numerics, DOUBLE PRECISION per the float64-tensor rule, in
    # the trained feature list's order.
    CallMinutes: Mapped[float] = mapped_column(sa.Double)
    DataUsageGB: Mapped[float] = mapped_column(sa.Double)
    SMSCount: Mapped[float] = mapped_column(sa.Double)
    InternetSessions: Mapped[float] = mapped_column(sa.Double)
    LateFee: Mapped[float] = mapped_column(sa.Double)
    DiscountsApplied: Mapped[float] = mapped_column(sa.Double)
    SupportInteractionCount: Mapped[float] = mapped_column(sa.Double)
    ResolutionTimeMinutes: Mapped[float] = mapped_column(sa.Double)
    SatisfactionScore: Mapped[float] = mapped_column(sa.Double)
    EscalationFlag: Mapped[float] = mapped_column(sa.Double)

    __table_args__ = (
        sa.Index("customers_cycle_idx", "CustomerID", "BillingCycleStart"),
        sa.Index("customers_region_idx", "region"),
        sa.Index("customers_plan_type_idx", "plan_type"),
    )


class Transaction(Base):
    """Original RAFM rows with the generator-added customer_id join key."""

    __tablename__ = "transactions"

    id: Mapped[int] = _surrogate_key()
    customer_id: Mapped[str] = mapped_column(Text)
    Call_Duration: Mapped[float] = mapped_column(sa.Double)
    Data_Usage: Mapped[float] = mapped_column(sa.Double)
    Sms_Count: Mapped[int] = mapped_column(sa.Integer)
    Roaming_Indicator: Mapped[int] = mapped_column(
        sa.SmallInteger, sa.CheckConstraint('"Roaming_Indicator" IN (0, 1)')
    )
    MobileWallet_Use: Mapped[int] = mapped_column(
        sa.SmallInteger, sa.CheckConstraint('"MobileWallet_Use" IN (0, 1)')
    )
    Cost: Mapped[float] = mapped_column(sa.Double)
    Personal_Pin_Used: Mapped[int] = mapped_column(sa.Integer)
    Cellular_Location_Distance: Mapped[float] = mapped_column(sa.Double)
    Avg_Call_Duration: Mapped[float] = mapped_column(sa.Double)
    Avg_Data_Usage: Mapped[float] = mapped_column(sa.Double)
    Avg_Cost: Mapped[float] = mapped_column(sa.Double)
    Plan_Type: Mapped[str] = mapped_column(Text)
    Fraud: Mapped[int] = mapped_column(sa.SmallInteger, sa.CheckConstraint('"Fraud" IN (0, 1)'))

    __table_args__ = (sa.Index("transactions_customer_idx", "customer_id"),)


class ChatSession(Base):
    """Agent conversation header; the backend writes it through data-api."""

    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = _uuid_key()
    title: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _timestamp()
    updated_at: Mapped[datetime] = _timestamp()


class ChatMessage(Base):
    """One chat turn; append-only, positions 1-based monotonic per session."""

    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = _uuid_key()
    session_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey("chat_sessions.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(BigInteger)
    role: Mapped[str] = mapped_column(
        Text, sa.CheckConstraint("role IN ('user', 'assistant', 'tool')")
    )
    content: Mapped[str] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _timestamp()

    __table_args__ = (
        sa.UniqueConstraint("session_id", "position", name="chat_messages_session_position_unique"),
        sa.Index("chat_messages_session_idx", "session_id"),
    )


class ScoringRun(Base):
    """On-demand scoring run state and progress (survives restarts)."""

    __tablename__ = "scoring_runs"

    id: Mapped[uuid.UUID] = _uuid_key()
    status: Mapped[str] = mapped_column(
        Text,
        sa.CheckConstraint("status IN ('pending', 'processing', 'completed', 'failed')"),
    )
    created_at: Mapped[datetime] = _timestamp()
    started_at: Mapped[datetime | None] = _timestamp(default_now=False)
    finished_at: Mapped[datetime | None] = _timestamp(default_now=False)
    total_customers: Mapped[int] = mapped_column(sa.Integer, server_default=sa.text("0"))
    processed_customers: Mapped[int] = mapped_column(sa.Integer, server_default=sa.text("0"))
    failed_customers: Mapped[int] = mapped_column(sa.Integer, server_default=sa.text("0"))
    error: Mapped[str | None] = mapped_column(Text)


class Prediction(Base):
    """One persisted prediction row; idempotent per (run, model, customer, tx)."""

    __tablename__ = "predictions"

    id: Mapped[uuid.UUID] = _uuid_key()
    run_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey("scoring_runs.id", ondelete="CASCADE")
    )
    model: Mapped[str] = mapped_column(
        Text, sa.CheckConstraint("model IN ('churn', 'fraud', 'qoe')")
    )
    customer_id: Mapped[str] = mapped_column(Text)
    transaction_id: Mapped[int] = mapped_column(BigInteger, server_default=sa.text("0"))
    label: Mapped[str] = mapped_column(Text)
    score: Mapped[float] = mapped_column(sa.Double)
    created_at: Mapped[datetime] = _timestamp()

    __table_args__ = (
        sa.UniqueConstraint(
            "run_id",
            "model",
            "customer_id",
            "transaction_id",
            name="predictions_unique_row",
        ),
        sa.CheckConstraint(
            "model <> 'fraud' OR transaction_id > 0",
            name="predictions_fraud_needs_transaction",
        ),
        sa.CheckConstraint(
            "model = 'fraud' OR transaction_id = 0",
            name="predictions_customer_level_zero_tx",
        ),
        sa.Index("predictions_run_model_idx", "run_id", "model"),
        sa.Index("predictions_run_customer_idx", "run_id", "customer_id"),
    )


class SeedMarker(Base):
    """Data-generator idempotency marker; exactly one row (id = 1)."""

    __tablename__ = "seed_marker"

    id: Mapped[int] = mapped_column(
        sa.SmallInteger,
        sa.CheckConstraint("id = 1"),
        primary_key=True,
        server_default=sa.text("1"),
    )
    generator_version: Mapped[str] = mapped_column(Text)
    config_hash: Mapped[str] = mapped_column(Text)
    seeded_at: Mapped[datetime] = _timestamp()
