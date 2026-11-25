from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Protocol

from pydantic import BaseModel, Field

from telco_data_store.fetch import CustomerDataFetcher
from telco_prediction.cache import PredictionCache, stable_cache_key
from telco_prediction.errors import ChurnPredictionError, InferenceError

CHURN_FETCH_FIELDS = (
    "customer_id",
    "latest_billing_cycle_start",
    "latest_total_bill_amount",
    "plan_type",
)


class ChurnInferenceClient(Protocol):
    async def infer(
        self, inputs: Sequence[Sequence[float]], *, datatype: str = "FP32"
    ) -> Sequence[Sequence[float]]: ...


class ChurnModelConfig(BaseModel):
    model_id: str = "telco-churn-lightgbm"
    model_version: str = "1"
    input_name: str = "INPUTS"
    output_name: str = "OUTPUT"
    datatype: str = "FP32"
    feature_names: tuple[str, ...] = ("latest_total_bill_amount", "plan_type")
    plan_type_encoding: dict[str, float] = Field(
        default_factory=lambda: {"prepaid": 0.0, "postpaid": 1.0}
    )
    positive_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    positive_label: str = "Will Churn"
    negative_label: str = "Will Not Churn"
    batch_size: int = Field(default=512, ge=1)


class ChurnPrediction(BaseModel):
    customer_id: str
    churn_label: str
    probability: float


class ChurnPredictor:
    def __init__(
        self,
        fetcher: CustomerDataFetcher,
        inference_client: ChurnInferenceClient,
        *,
        config: ChurnModelConfig | None = None,
        cache: PredictionCache[ChurnPrediction] | None = None,
    ):
        self.fetcher = fetcher
        self.inference_client = inference_client
        self.config = config or ChurnModelConfig()
        self.cache = cache or PredictionCache[ChurnPrediction]()

    async def predict_churn(self, customer_ids: Sequence[str]) -> list[ChurnPrediction]:
        unique_ids = list(dict.fromkeys(customer_ids))
        if not unique_ids:
            return []

        try:
            fetched = await self.fetcher.fetch_customer_data(unique_ids, CHURN_FETCH_FIELDS)
        except Exception as error:
            raise ChurnPredictionError(
                f"failed to fetch churn features: {error}", retryable=True
            ) from error

        customers_by_id = {customer["customer_id"]: customer for customer in fetched.customers}
        predictions: dict[str, ChurnPrediction] = {}
        pending: list[tuple[str, list[float], dict[str, Any]]] = []

        for customer_id in unique_ids:
            customer = customers_by_id.get(customer_id)
            if customer is None:
                continue
            try:
                features = self._convert_customer(customer)
            except ValueError as error:
                raise ChurnPredictionError(str(error), retryable=False) from error

            cache_key = self._cache_key(customer, features)
            cached = self.cache.get(cache_key)
            if cached is None:
                pending.append((customer_id, features, customer))
            else:
                predictions[customer_id] = cached

        for offset in range(0, len(pending), self.config.batch_size):
            batch = pending[offset : offset + self.config.batch_size]
            try:
                outputs = await self.inference_client.infer(
                    [features for _, features, _ in batch], datatype=self.config.datatype
                )
            except InferenceError as error:
                raise ChurnPredictionError(str(error), retryable=error.retryable) from error
            except Exception as error:
                raise ChurnPredictionError(
                    f"failed to score churn batch: {error}", retryable=True
                ) from error

            if len(outputs) != len(batch):
                raise ChurnPredictionError(
                    f"churn model returned {len(outputs)} predictions for {len(batch)} customers",
                    retryable=False,
                )

            for (customer_id, features, customer), output in zip(batch, outputs, strict=True):
                prediction = self._prediction(customer_id, output)
                self.cache.set(self._cache_key(customer, features), prediction)
                predictions[customer_id] = prediction

        return [
            predictions[customer_id]
            for customer_id in unique_ids
            if customer_id in predictions
        ]

    def _convert_customer(self, customer: dict[str, Any]) -> list[float]:
        plan_type = customer.get("plan_type")
        encoded_plan = self.config.plan_type_encoding.get(str(plan_type))
        if encoded_plan is None:
            raise ValueError(f"plan_type has no configured churn encoding: {plan_type!r}")

        try:
            bill_amount = float(customer["latest_total_bill_amount"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("latest_total_bill_amount must be numeric") from error
        if not math.isfinite(bill_amount) or not math.isfinite(encoded_plan):
            raise ValueError("churn features must be finite numbers")

        if self.config.feature_names != ("latest_total_bill_amount", "plan_type"):
            raise ValueError("unsupported churn feature contract")
        return [bill_amount, encoded_plan]

    def _cache_key(self, customer: dict[str, Any], features: Sequence[float]) -> str:
        return stable_cache_key(
            {
                "kind": "telco.churn.prediction.v1",
                "customer_id": customer["customer_id"],
                "model_id": self.config.model_id,
                "model_version": self.config.model_version,
                "features": dict(zip(self.config.feature_names, features, strict=True)),
                "billing_cycle_start": customer["latest_billing_cycle_start"],
                "output": {
                    "threshold": self.config.positive_threshold,
                    "positive_label": self.config.positive_label,
                    "negative_label": self.config.negative_label,
                },
            }
        )

    def _prediction(self, customer_id: str, output: Sequence[float]) -> ChurnPrediction:
        if len(output) not in (1, 2):
            raise ChurnPredictionError(
                f"churn model returned {len(output)} values per customer", retryable=False
            )
        try:
            probability = float(output[-1])
        except (TypeError, ValueError) as error:
            raise ChurnPredictionError(
                "churn model returned a non-numeric prediction", retryable=False
            ) from error
        if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
            raise ChurnPredictionError(
                f"churn model returned an invalid probability: {probability}", retryable=False
            )

        return ChurnPrediction(
            customer_id=customer_id,
            churn_label=(
                self.config.positive_label
                if probability >= self.config.positive_threshold
                else self.config.negative_label
            ),
            probability=probability,
        )
