"""The frozen domain I/O of the prediction tools.

Result models, label vocabularies, the batch cap, and the ``PredictionTools``
protocol — the surface frozen by ``contracts/prediction-tools-api.md``.
Domain inputs only: feature names, endpoint URLs, and wire formats never
appear in a signature or a result model, so swapping a serving backend
changes only the private transport helper inside this package.
"""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from common.models import BaseModel

ChurnLabel = Literal["Will Churn", "Will Not Churn"]
FraudLabel = Literal["Fraud", "Non-Fraud"]
ToolStatus = Literal["ok", "error"]

#: Inputs are chunked at this many items; chunking is invisible to callers.
MAX_BATCH_SIZE = 256


class ChurnPrediction(BaseModel):
    """One per-customer churn prediction on the latest billing cycle."""

    customer_id: str
    status: ToolStatus
    label: ChurnLabel | None  # None iff status == "error"
    churn_probability: float | None  # P(churn), [0, 1]; None iff error
    error: str | None  # summary when status == "error"


class FraudPrediction(BaseModel):
    """One per-transaction fraud prediction."""

    transaction_id: int
    customer_id: str
    status: ToolStatus
    label: FraudLabel | None  # None iff status == "error"
    fraud_probability: float | None  # P(fraud), [0, 1]; None iff error
    error: str | None


class QoePrediction(BaseModel):
    """One per-customer QoE prediction, key-for-key with the Flask schema."""

    customer_id: str
    status: ToolStatus
    qoe: float | None  # None iff error
    satellites: int | None
    download: float | None
    upload: float | None
    latency: float | None
    error: str | None


@runtime_checkable
class PredictionTools(Protocol):
    """The frozen three-tool surface the tools and the shipped fake satisfy."""

    async def predict_churn(self, customer_ids: list[str]) -> list[ChurnPrediction]:
        """Per-customer churn prediction on the latest billing cycle."""
        ...

    async def predict_fraud(self, transaction_ids: list[int]) -> list[FraudPrediction]:
        """Per-transaction fraud prediction."""
        ...

    async def predict_qoe(self, customer_ids: list[str]) -> list[QoePrediction]:
        """Per-customer QoE prediction at the customer's location."""
        ...
