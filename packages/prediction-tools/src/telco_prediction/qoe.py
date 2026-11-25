from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Protocol

from pydantic import BaseModel, Field

from telco_data_store.fetch import CustomerDataFetcher
from telco_prediction.cache import PredictionCache, stable_cache_key
from telco_prediction.errors import InferenceError, QoePredictionError

QOE_FEATURE_NAMES = ("latitude", "longitude", "season", "weather")
QOE_FETCH_FIELDS = ("customer_id", *QOE_FEATURE_NAMES)


class QoeInferenceClient(Protocol):
    async def infer(
        self, inputs: Sequence[Sequence[float]], *, datatype: str = "FP32"
    ) -> Sequence[Sequence[float]]: ...


class QoeModelConfig(BaseModel):
    model_id: str = "telco-qoe-starlink"
    model_version: str = "1"
    input_name: str = "INPUTS"
    output_name: str = "OUTPUT"
    datatype: str = "FP32"
    feature_names: tuple[str, ...] = QOE_FEATURE_NAMES
    season_encoding: dict[str, float] = Field(
        default_factory=lambda: {
            "winter": 0.0,
            "spring": 1.0,
            "summer": 2.0,
            "autumn": 3.0,
            "fall": 3.0,
        }
    )
    weather_encoding: dict[str, float] = Field(
        default_factory=lambda: {
            "clear": 0.0,
            "cloudy": 1.0,
            "rain": 2.0,
            "snow": 3.0,
        }
    )
    score_min: float = 0.0
    score_max: float = 10.0
    batch_size: int = Field(default=1024, ge=1)


class QoePrediction(BaseModel):
    customer_id: str
    latitude: float
    longitude: float
    qoe_score: float


class QoePredictor:
    def __init__(
        self,
        fetcher: CustomerDataFetcher,
        inference_client: QoeInferenceClient,
        *,
        config: QoeModelConfig | None = None,
        cache: PredictionCache[QoePrediction] | None = None,
    ):
        self.fetcher = fetcher
        self.inference_client = inference_client
        self.config = config or QoeModelConfig()
        self.cache = cache or PredictionCache[QoePrediction]()

    async def predict_qoe(self, customer_ids: Sequence[str]) -> list[QoePrediction]:
        unique_ids = list(dict.fromkeys(customer_ids))
        if not unique_ids:
            return []

        try:
            fetched = await self.fetcher.fetch_customer_data(unique_ids, QOE_FETCH_FIELDS)
        except Exception as error:
            raise QoePredictionError(
                f"failed to fetch QoE features: {error}", retryable=True
            ) from error

        customers_by_id = {customer["customer_id"]: customer for customer in fetched.customers}
        predictions: dict[str, QoePrediction] = {}
        pending: list[tuple[dict[str, Any], list[float]]] = []

        for customer_id in unique_ids:
            customer = customers_by_id.get(customer_id)
            if customer is None:
                continue
            try:
                features = self._convert_customer(customer)
            except ValueError as error:
                raise QoePredictionError(str(error), retryable=False) from error

            cache_key = self._cache_key(customer, features)
            cached = self.cache.get(cache_key)
            if cached is None:
                pending.append((customer, features))
            else:
                predictions[customer_id] = cached

        for offset in range(0, len(pending), self.config.batch_size):
            batch = pending[offset : offset + self.config.batch_size]
            try:
                outputs = await self.inference_client.infer(
                    [features for _, features in batch], datatype=self.config.datatype
                )
            except InferenceError as error:
                raise QoePredictionError(str(error), retryable=error.retryable) from error
            except Exception as error:
                raise QoePredictionError(
                    f"failed to score QoE batch: {error}", retryable=True
                ) from error

            if len(outputs) != len(batch):
                raise QoePredictionError(
                    f"QoE model returned {len(outputs)} predictions for {len(batch)} customers",
                    retryable=False,
                )

            for (customer, features), output in zip(batch, outputs, strict=True):
                prediction = self._prediction(customer, output)
                self.cache.set(self._cache_key(customer, features), prediction)
                predictions[customer["customer_id"]] = prediction

        return [
            predictions[customer_id]
            for customer_id in unique_ids
            if customer_id in predictions
        ]

    def _convert_customer(self, customer: dict[str, Any]) -> list[float]:
        feature_set = set(self.config.feature_names)
        if (
            len(feature_set) != len(self.config.feature_names)
            or feature_set != set(QOE_FEATURE_NAMES)
        ):
            raise ValueError("unsupported QoE feature contract")

        features: list[float] = []
        for feature_name in self.config.feature_names:
            if feature_name in ("latitude", "longitude"):
                try:
                    value = float(customer[feature_name])
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError(f"{feature_name} must be numeric") from error
            else:
                encoding = (
                    self.config.season_encoding
                    if feature_name == "season"
                    else self.config.weather_encoding
                )
                category = customer.get(feature_name)
                value = encoding.get(str(category))
                if value is None:
                    raise ValueError(f"{feature_name} has no configured QoE encoding: {category!r}")

            if not math.isfinite(value):
                raise ValueError("QoE features must be finite numbers")
            features.append(value)
        return features

    def _cache_key(self, customer: dict[str, Any], features: Sequence[float]) -> str:
        return stable_cache_key(
            {
                "kind": "telco.qoe.prediction.v1",
                "customer_id": customer["customer_id"],
                "model_id": self.config.model_id,
                "model_version": self.config.model_version,
                "features": dict(zip(self.config.feature_names, features, strict=True)),
                "output": {
                    "score_min": self.config.score_min,
                    "score_max": self.config.score_max,
                },
            }
        )

    def _prediction(self, customer: dict[str, Any], output: Sequence[float]) -> QoePrediction:
        if len(output) != 1:
            raise QoePredictionError(
                f"QoE model returned {len(output)} values per customer", retryable=False
            )
        try:
            score = float(output[0])
        except (TypeError, ValueError) as error:
            raise QoePredictionError(
                "QoE model returned a non-numeric prediction", retryable=False
            ) from error
        if not math.isfinite(score) or not (
            self.config.score_min <= score <= self.config.score_max
        ):
            raise QoePredictionError(
                f"QoE model returned an invalid score: {score}", retryable=False
            )

        return QoePrediction(
            customer_id=customer["customer_id"],
            latitude=float(customer["latitude"]),
            longitude=float(customer["longitude"]),
            qoe_score=score,
        )
