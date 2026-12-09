"""Public record DTOs — the schema-hiding layer.

Every DTO is a Pydantic model returned at the package boundary, fully
materialized inside the caller's session context: after the session closes,
every declared field is plain data (no lazy loads, no ``MissingGreenlet``).
Field names use the schema's column names verbatim (source-verbatim for
dataset columns, snake_case for quickstart-added ones — see
``contracts/schema.sql``).

``CustomerRecord`` and ``TransactionRecord`` are the only records fetched
under an optional ``fields`` projection; their fields are therefore
``| None = None`` — ``None`` means *not fetched under a projection*, never a
stored NULL (full fetches populate every field). All other records keep
required fields because their fetchers take no projection.
"""

from __future__ import annotations

import datetime
from typing import Literal
from uuid import UUID

from common.models import BaseModel

ScoringStatus = Literal["pending", "processing", "completed", "failed"]
PredictionModel = Literal["churn", "fraud", "qoe"]
ChatRole = Literal["user", "assistant", "tool"]


class CustomerRecord(BaseModel):
    """One ``customers`` billing-cycle row (the table is cycle-grain)."""

    CustomerID: str | None = None
    BillingCycleStart: datetime.date | None = None
    BillingCycleEnd: datetime.date | None = None
    PaymentDueDate: datetime.date | None = None
    LastInteractionDate: datetime.date | None = None
    PaymentStatus: str | None = None
    PrimaryIssueType: str | None = None
    SupportChannel: str | None = None
    TotalBillAmount: float | None = None
    Churn: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    region: str | None = None
    season: str | None = None
    weather: str | None = None
    plan_type: str | None = None
    dollar_weight: float | None = None
    CallMinutes: float | None = None
    DataUsageGB: float | None = None
    SMSCount: float | None = None
    InternetSessions: float | None = None
    LateFee: float | None = None
    DiscountsApplied: float | None = None
    SupportInteractionCount: float | None = None
    ResolutionTimeMinutes: float | None = None
    SatisfactionScore: float | None = None
    EscalationFlag: float | None = None


class TransactionRecord(BaseModel):
    """One ``transactions`` row; ``id`` is the transaction reference."""

    id: int | None = None
    customer_id: str | None = None
    Call_Duration: float | None = None
    Data_Usage: float | None = None
    Sms_Count: int | None = None
    Roaming_Indicator: int | None = None
    MobileWallet_Use: int | None = None
    Cost: float | None = None
    Personal_Pin_Used: int | None = None
    Cellular_Location_Distance: float | None = None
    Avg_Call_Duration: float | None = None
    Avg_Data_Usage: float | None = None
    Avg_Cost: float | None = None
    Plan_Type: str | None = None
    Fraud: int | None = None


class ChurnFeaturesRecord(BaseModel):
    """Latest-cycle-per-customer row: max BillingCycleStart per CustomerID.

    Ties are broken by the lowest surrogate id. Exactly one row per
    requested customer that exists; requested-but-missing customers are
    simply absent.
    """

    CustomerID: str
    BillingCycleStart: datetime.date
    PaymentStatus: str
    PrimaryIssueType: str
    SupportChannel: str
    TotalBillAmount: float
    CallMinutes: float
    DataUsageGB: float
    SMSCount: float
    InternetSessions: float
    LateFee: float
    DiscountsApplied: float
    SupportInteractionCount: float
    ResolutionTimeMinutes: float
    SatisfactionScore: float
    EscalationFlag: float


class CustomerLocationRecord(BaseModel):
    """Per-customer QoE inputs for ``predict_qoe``."""

    CustomerID: str
    latitude: float
    longitude: float
    season: str
    weather: str
    region: str


class RegionQoe(BaseModel):
    """Average QoE for one region over a completed run's qoe predictions."""

    region: str
    avg_qoe: float
    customers_scored: int


class MetricsSummary(BaseModel):
    """Dashboard metrics computed SQL-side from the latest completed run.

    Every metric field is None when no completed run exists (run_id None);
    the shape never changes between those two states.
    """

    run_id: UUID | None
    generated_at: datetime.datetime
    customers_scored: int | None
    transactions_scored: int | None
    overall_churn_rate: float | None
    fraud_count: int | None
    avg_qoe_by_region: list[RegionQoe] | None
    worst_region: str | None
    revenue_at_risk: float | None
    total_revenue_scored: float | None


class ScoringRunRecord(BaseModel):
    """Status and progress of one scoring run (queryable after restarts)."""

    run_id: UUID
    status: ScoringStatus
    created_at: datetime.datetime
    started_at: datetime.datetime | None
    finished_at: datetime.datetime | None
    total_customers: int
    processed_customers: int
    failed_customers: int
    error: str | None


class PredictionWrite(BaseModel):
    """One persisted prediction row.

    ``transaction_id`` stays 0 for customer-level models (churn, qoe); fraud
    predictions carry the real transaction id.
    """

    model: PredictionModel
    customer_id: str
    transaction_id: int = 0
    label: str
    score: float


class ChatSessionRecord(BaseModel):
    """One chat session header."""

    session_id: UUID
    title: str | None
    created_at: datetime.datetime
    updated_at: datetime.datetime


class ChatMessageRecord(BaseModel):
    """One persisted chat message; positions are 1-based monotonic."""

    message_id: UUID
    session_id: UUID
    position: int
    role: ChatRole
    content: str
    tool_name: str | None
    created_at: datetime.datetime


class ChatMessageWrite(BaseModel):
    """One message to append to a session (in list order)."""

    role: ChatRole
    content: str
    tool_name: str | None = None
