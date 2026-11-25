from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class ScoringStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ScoringRunResponse(BaseModel):
    id: UUID
    status: ScoringStatus
    started_at: datetime
    completed_at: datetime | None
    customer_count: int
    transaction_count: int
    churn_prediction_count: int
    fraud_prediction_count: int
    qoe_prediction_count: int
    fraud_count: int
    error_message: str | None


class RegionMetric(BaseModel):
    region: str
    average_qoe: float
    customer_count: int


class OverallMetric(BaseModel):
    churn_rate: float | None
    fraud_count: int
    average_qoe: float | None


class MetricsResponse(BaseModel):
    run: ScoringRunResponse | None
    overall: OverallMetric
    regions: list[RegionMetric] = Field(default_factory=list)
    worst_region: RegionMetric | None
    empty: bool = True


class HealthResponse(BaseModel):
    status: str


class ErrorResponse(BaseModel):
    detail: Any


class ChatRequest(BaseModel):
    session_id: UUID | None = None
    message: str = Field(min_length=1, max_length=4000)


class ChatResponse(BaseModel):
    session_id: UUID
    question: str
    answer: str
    created_at: datetime
