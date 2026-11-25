from __future__ import annotations

import pytest

from telco_data_store.fetch import CustomerDataResult
from telco_prediction.cache import PredictionCache
from telco_prediction.errors import InferenceError, QoePredictionError
from telco_prediction.qoe import QoeModelConfig, QoePrediction, QoePredictor


class RecordingQoeClient:
    def __init__(self) -> None:
        self.inputs: list[list[list[float]]] = []
        self.datatypes: list[str] = []
        self.fail_next = False
        self.invalid_score = False

    async def infer(self, inputs, *, datatype: str = "FP32"):
        if self.fail_next:
            self.fail_next = False
            raise InferenceError("upstream unavailable", retryable=True)
        self.inputs.append([list(row) for row in inputs])
        self.datatypes.append(datatype)
        if self.invalid_score:
            return [[float("nan")] for _ in inputs]
        return [[min(row[0] + 1.0, 9.5)] for row in inputs]


class FakeCustomerFetcher:
    def __init__(self) -> None:
        self.customers = {
            "C1": {
                "customer_id": "C1",
                "latitude": 1.2,
                "longitude": 1.4,
                "season": "winter",
                "weather": "clear",
            },
            "C2": {
                "customer_id": "C2",
                "latitude": 11.2,
                "longitude": 11.4,
                "season": "summer",
                "weather": "rain",
            },
        }
        self.requested_fields: tuple[str, ...] | None = None

    async def fetch_customer_data(self, customer_ids, fields=None):
        self.requested_fields = tuple(fields) if fields is not None else None
        return CustomerDataResult(
            customers=[
                self.customers[customer_id]
                for customer_id in customer_ids
                if customer_id in self.customers
            ]
        )


async def test_predict_qoe_fetches_and_converts_location_context() -> None:
    client = RecordingQoeClient()
    fetcher = FakeCustomerFetcher()
    predictor = QoePredictor(fetcher, client, cache=PredictionCache[QoePrediction]())

    predictions = await predictor.predict_qoe(["UNKNOWN", "C1", "C1"])

    assert [
        (prediction.customer_id, prediction.latitude, prediction.qoe_score)
        for prediction in predictions
    ] == [("C1", 1.2, 2.2)]
    assert predictions[0].longitude == 1.4
    assert client.inputs == [[[1.2, 1.4, 0.0, 0.0]]]
    assert client.datatypes == ["FP32"]
    assert fetcher.requested_fields == ("customer_id", "latitude", "longitude", "season", "weather")


async def test_predict_qoe_preserves_batch_request_association() -> None:
    client = RecordingQoeClient()
    predictor = QoePredictor(FakeCustomerFetcher(), client)

    predictions = await predictor.predict_qoe(["C2", "C1"])

    assert client.inputs == [
        [[11.2, 11.4, 2.0, 2.0], [1.2, 1.4, 0.0, 0.0]]
    ]
    assert [
        (prediction.customer_id, prediction.latitude, prediction.longitude, prediction.qoe_score)
        for prediction in predictions
    ] == [("C2", 11.2, 11.4, 9.5), ("C1", 1.2, 1.4, 2.2)]


async def test_predict_qoe_failure_is_retryable_and_not_cached() -> None:
    client = RecordingQoeClient()
    cache = PredictionCache[QoePrediction]()
    predictor = QoePredictor(FakeCustomerFetcher(), client, cache=cache)
    client.fail_next = True

    with pytest.raises(QoePredictionError, match="upstream unavailable") as error:
        await predictor.predict_qoe(["C1"])
    assert error.value.retryable is True
    assert cache.size == 0

    predictions = await predictor.predict_qoe(["C1"])
    assert predictions[0].qoe_score == 2.2
    assert cache.size == 1


async def test_predict_qoe_rejects_invalid_model_output() -> None:
    client = RecordingQoeClient()
    client.invalid_score = True
    predictor = QoePredictor(FakeCustomerFetcher(), client)

    with pytest.raises(QoePredictionError, match="invalid score"):
        await predictor.predict_qoe(["C1"])


async def test_qoe_cache_repeats_once_and_invalidates_on_context_change() -> None:
    client = RecordingQoeClient()
    fetcher = FakeCustomerFetcher()
    cache = PredictionCache[QoePrediction]()
    config = QoeModelConfig()
    predictor = QoePredictor(fetcher, client, config=config, cache=cache)

    await predictor.predict_qoe(["C1"])
    await predictor.predict_qoe(["C1"])
    assert len(client.inputs) == 1
    assert cache.hits == 1

    fetcher.customers["C1"]["weather"] = "rain"
    await predictor.predict_qoe(["C1"])
    assert client.inputs[-1] == [[1.2, 1.4, 0.0, 2.0]]

    config.model_version = "2"
    await predictor.predict_qoe(["C1"])
    assert len(client.inputs) == 3
