"""The shipped in-memory fake of the prediction tools.

``FakePredictionTools`` satisfies the same ``PredictionTools`` protocol as
the real tool functions, so the backend's agent-loop and scoring tests run
with no live model endpoints. Results are deterministic — derived from a
stable hash of the input id — and honor the frozen batch semantics:
order-preserving, output length always equal to input length, and in-place
error slots for the configured failing ids. Fraud results carry a synthetic
customer id (the real tool reads it from the store).
"""

from __future__ import annotations

import hashlib

from predictions.models import ChurnPrediction, FraudPrediction, QoePrediction


def _stable_fraction(namespace: str, item: str | int) -> float:
    """Derive a deterministic fraction in [0, 1) from namespace and item."""
    digest = hashlib.sha256(f"{namespace}:{item}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


class FakePredictionTools:
    """Deterministic in-memory stand-in for the three prediction tools."""

    def __init__(
        self,
        *,
        failing_customer_ids: frozenset[str] = frozenset(),
        failing_transaction_ids: frozenset[int] = frozenset(),
    ) -> None:
        """Configure which ids produce in-place error slots."""
        self._failing_customer_ids = failing_customer_ids
        self._failing_transaction_ids = failing_transaction_ids

    async def predict_churn(self, customer_ids: list[str]) -> list[ChurnPrediction]:
        """One deterministic churn prediction per input id, in input order."""
        return [self._churn(customer_id) for customer_id in customer_ids]

    async def predict_fraud(self, transaction_ids: list[int]) -> list[FraudPrediction]:
        """One deterministic fraud prediction per transaction id, in order."""
        return [self._fraud(transaction_id) for transaction_id in transaction_ids]

    async def predict_qoe(self, customer_ids: list[str]) -> list[QoePrediction]:
        """One deterministic QoE prediction per input id, in input order."""
        return [self._qoe(customer_id) for customer_id in customer_ids]

    def _churn(self, customer_id: str) -> ChurnPrediction:
        if customer_id in self._failing_customer_ids:
            return ChurnPrediction(
                customer_id=customer_id,
                status="error",
                label=None,
                churn_probability=None,
                error=f"unknown customer id {customer_id!r}",
            )
        probability = _stable_fraction("predict_churn", customer_id)
        return ChurnPrediction(
            customer_id=customer_id,
            status="ok",
            label="Will Churn" if probability >= 0.5 else "Will Not Churn",
            churn_probability=probability,
            error=None,
        )

    def _fraud(self, transaction_id: int) -> FraudPrediction:
        if transaction_id in self._failing_transaction_ids:
            return FraudPrediction(
                transaction_id=transaction_id,
                customer_id="",
                status="error",
                label=None,
                fraud_probability=None,
                error=f"unknown transaction id {transaction_id}",
            )
        probability = _stable_fraction("predict_fraud", transaction_id)
        return FraudPrediction(
            transaction_id=transaction_id,
            customer_id=f"CUST-{transaction_id}",
            status="ok",
            label="Fraud" if probability >= 0.5 else "Non-Fraud",
            fraud_probability=probability,
            error=None,
        )

    def _qoe(self, customer_id: str) -> QoePrediction:
        if customer_id in self._failing_customer_ids:
            return QoePrediction(
                customer_id=customer_id,
                status="error",
                qoe=None,
                satellites=None,
                download=None,
                upload=None,
                latency=None,
                error=f"unknown customer id {customer_id!r}",
            )
        fraction = _stable_fraction("predict_qoe", customer_id)
        return QoePrediction(
            customer_id=customer_id,
            status="ok",
            qoe=round(fraction * 100, 6),
            satellites=int(fraction * 20) + 5,
            download=round(50.0 + fraction * 150.0, 6),
            upload=round(5.0 + fraction * 20.0, 6),
            latency=round(20.0 + fraction * 60.0, 6),
            error=None,
        )
