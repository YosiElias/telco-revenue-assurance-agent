from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from typing import Any, Protocol

from pydantic import BaseModel, Field

from telco_data_store.fetch import CustomerDataFetcher
from telco_prediction.cache import PredictionCache, stable_cache_key
from telco_prediction.errors import FraudPredictionError, InferenceError

FRAUD_FEATURE_NAMES = (
    "plan_type",
    "call_duration",
    "data_usage",
    "sms_count",
    "roaming_indicator",
    "mobile_wallet_use",
    "cost",
    "cellular_location_distance",
    "personal_pin_used",
    "avg_call_duration",
    "avg_data_usage",
    "avg_cost",
)
FRAUD_FETCH_FIELDS = ("transaction_id", "customer_id", *FRAUD_FEATURE_NAMES)
BOOLEAN_FEATURE_NAMES = frozenset(
    {"roaming_indicator", "mobile_wallet_use", "personal_pin_used"}
)


class FraudInferenceClient(Protocol):
    async def infer(
        self, inputs: Sequence[Sequence[float]], *, datatype: str = "FP32"
    ) -> Sequence[Sequence[float]]: ...


class FraudModelConfig(BaseModel):
    model_id: str = "telco-fraud-sklearn"
    model_version: str = "1"
    input_name: str = "INPUTS"
    output_name: str = "OUTPUT"
    datatype: str = "FP32"
    feature_names: tuple[str, ...] = FRAUD_FEATURE_NAMES
    plan_type_encoding: dict[str, float] = Field(
        default_factory=lambda: {"prepaid": 0.0, "postpaid": 1.0}
    )
    positive_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    positive_label: str = "Fraud"
    negative_label: str = "Non-Fraud"
    batch_size: int = Field(default=1024, ge=1)


class FraudPrediction(BaseModel):
    transaction_id: str
    customer_id: str
    fraud_label: str
    probability: float


class FraudPredictor:
    def __init__(
        self,
        fetcher: CustomerDataFetcher,
        inference_client: FraudInferenceClient,
        *,
        config: FraudModelConfig | None = None,
        cache: PredictionCache[FraudPrediction] | None = None,
    ):
        self.fetcher = fetcher
        self.inference_client = inference_client
        self.config = config or FraudModelConfig()
        self.cache = cache or PredictionCache[FraudPrediction]()

    async def predict_fraud(self, customer_ids: Sequence[str]) -> list[FraudPrediction]:
        unique_ids = list(dict.fromkeys(customer_ids))
        if not unique_ids:
            return []

        try:
            fetched = await self.fetcher.fetch_customer_data(unique_ids, FRAUD_FETCH_FIELDS)
        except Exception as error:
            raise FraudPredictionError(
                f"failed to fetch fraud features: {error}", retryable=True
            ) from error

        transactions_by_customer: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for transaction in fetched.transactions:
            transactions_by_customer[transaction["customer_id"]].append(transaction)
        ordered_transactions = [
            transaction
            for customer_id in unique_ids
            for transaction in transactions_by_customer[customer_id]
        ]

        predictions: dict[str, FraudPrediction] = {}
        pending: list[tuple[dict[str, Any], list[float]]] = []
        for transaction in ordered_transactions:
            try:
                features = self._convert_transaction(transaction)
            except ValueError as error:
                raise FraudPredictionError(str(error), retryable=False) from error

            cache_key = self._cache_key(transaction, features)
            cached = self.cache.get(cache_key)
            if cached is None:
                pending.append((transaction, features))
            else:
                predictions[transaction["transaction_id"]] = cached

        for offset in range(0, len(pending), self.config.batch_size):
            batch = pending[offset : offset + self.config.batch_size]
            try:
                outputs = await self.inference_client.infer(
                    [features for _, features in batch], datatype=self.config.datatype
                )
            except InferenceError as error:
                raise FraudPredictionError(str(error), retryable=error.retryable) from error
            except Exception as error:
                raise FraudPredictionError(
                    f"failed to score fraud batch: {error}", retryable=True
                ) from error

            if len(outputs) != len(batch):
                raise FraudPredictionError(
                    f"fraud model returned {len(outputs)} predictions for "
                    f"{len(batch)} transactions",
                    retryable=False,
                )

            for (transaction, features), output in zip(batch, outputs, strict=True):
                prediction = self._prediction(transaction, output)
                self.cache.set(self._cache_key(transaction, features), prediction)
                predictions[transaction["transaction_id"]] = prediction

        return [
            predictions[transaction["transaction_id"]]
            for transaction in ordered_transactions
            if transaction["transaction_id"] in predictions
        ]

    def _convert_transaction(self, transaction: dict[str, Any]) -> list[float]:
        feature_set = set(self.config.feature_names)
        if (
            len(feature_set) != len(self.config.feature_names)
            or feature_set != set(FRAUD_FEATURE_NAMES)
        ):
            raise ValueError("unsupported fraud feature contract")

        features: list[float] = []
        for feature_name in self.config.feature_names:
            value: float
            if feature_name == "plan_type":
                plan_type = transaction.get("plan_type")
                encoded_plan = self.config.plan_type_encoding.get(str(plan_type))
                if encoded_plan is None:
                    raise ValueError(f"plan_type has no configured fraud encoding: {plan_type!r}")
                value = encoded_plan
            elif feature_name in BOOLEAN_FEATURE_NAMES:
                value = self._boolean_value(transaction, feature_name)
            else:
                try:
                    value = float(transaction[feature_name])
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError(f"{feature_name} must be numeric") from error

            if not math.isfinite(value):
                raise ValueError("fraud features must be finite numbers")
            features.append(value)
        return features

    def _boolean_value(self, transaction: dict[str, Any], feature_name: str) -> float:
        value = transaction.get(feature_name)
        if value is True or value == 1:
            return 1.0
        if value is False or value == 0:
            return 0.0
        raise ValueError(f"{feature_name} must be a boolean")

    def _cache_key(
        self, transaction: dict[str, Any], features: Sequence[float]
    ) -> str:
        return stable_cache_key(
            {
                "kind": "telco.fraud.prediction.v1",
                "transaction_id": transaction["transaction_id"],
                "customer_id": transaction["customer_id"],
                "model_id": self.config.model_id,
                "model_version": self.config.model_version,
                "features": dict(zip(self.config.feature_names, features, strict=True)),
                "output": {
                    "threshold": self.config.positive_threshold,
                    "positive_label": self.config.positive_label,
                    "negative_label": self.config.negative_label,
                },
            }
        )

    def _prediction(
        self, transaction: dict[str, Any], output: Sequence[float]
    ) -> FraudPrediction:
        if len(output) not in (1, 2):
            raise FraudPredictionError(
                f"fraud model returned {len(output)} values per transaction", retryable=False
            )
        try:
            probability = float(output[-1])
        except (TypeError, ValueError) as error:
            raise FraudPredictionError(
                "fraud model returned a non-numeric prediction", retryable=False
            ) from error
        if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
            raise FraudPredictionError(
                f"fraud model returned an invalid probability: {probability}", retryable=False
            )

        return FraudPrediction(
            transaction_id=transaction["transaction_id"],
            customer_id=transaction["customer_id"],
            fraud_label=(
                self.config.positive_label
                if probability >= self.config.positive_threshold
                else self.config.negative_label
            ),
            probability=probability,
        )
