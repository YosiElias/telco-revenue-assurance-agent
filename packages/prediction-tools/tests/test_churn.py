from __future__ import annotations

import pytest
from telco_prediction.cache import PredictionCache
from telco_prediction.churn import ChurnModelConfig, ChurnPrediction, ChurnPredictor
from telco_prediction.errors import ChurnPredictionError, InferenceError

from telco_data_store.fetch import CustomerDataResult


class RecordingChurnClient:
    def __init__(self) -> None:
        self.inputs: list[list[list[float]]] = []
        self.datatypes: list[str] = []
        self.fail_next = False
        self.invalid_probability = False

    async def infer(self, inputs, *, datatype: str = "FP32"):
        if self.fail_next:
            self.fail_next = False
            raise InferenceError("upstream unavailable", retryable=True)
        self.inputs.append([list(row) for row in inputs])
        self.datatypes.append(datatype)
        if self.invalid_probability:
            return [[1.5] for _ in inputs]
        return [[0.9] for _ in inputs]


class FakeCustomerFetcher:
    def __init__(self) -> None:
        self.customers = {
            "C1": {
                "customer_id": "C1",
                "latest_billing_cycle_start": "2024-02-01T00:00:00+00:00",
                "latest_total_bill_amount": 80.0,
                "plan_type": "prepaid",
            },
            "C2": {
                "customer_id": "C2",
                "latest_billing_cycle_start": "2024-02-01T00:00:00+00:00",
                "latest_total_bill_amount": 70.0,
                "plan_type": "postpaid",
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


async def test_predict_churn_converts_typed_fields_and_maps_domain_label() -> None:
    client = RecordingChurnClient()
    fetcher = FakeCustomerFetcher()
    predictor = ChurnPredictor(fetcher, client, cache=PredictionCache[ChurnPrediction]())

    predictions = await predictor.predict_churn(["UNKNOWN", "C1", "C1"])

    assert [(prediction.customer_id, prediction.churn_label) for prediction in predictions] == [
        ("C1", "Will Churn")
    ]
    assert predictions[0].probability == 0.9
    assert client.inputs == [[[80.0, 0.0]]]
    assert client.datatypes == ["FP32"]
    assert fetcher.requested_fields == (
        "customer_id",
        "latest_billing_cycle_start",
        "latest_total_bill_amount",
        "plan_type",
    )


async def test_predict_churn_converts_each_customer_in_request_order() -> None:
    client = RecordingChurnClient()
    predictor = ChurnPredictor(
        FakeCustomerFetcher(), client, cache=PredictionCache[ChurnPrediction]()
    )

    predictions = await predictor.predict_churn(["C2", "C1"])

    assert client.inputs == [[[70.0, 1.0], [80.0, 0.0]]]
    assert [prediction.customer_id for prediction in predictions] == ["C2", "C1"]


async def test_predict_churn_failure_is_retryable_and_not_cached() -> None:
    client = RecordingChurnClient()
    cache = PredictionCache[ChurnPrediction]()
    predictor = ChurnPredictor(FakeCustomerFetcher(), client, cache=cache)
    client.fail_next = True

    with pytest.raises(ChurnPredictionError, match="upstream unavailable") as error:
        await predictor.predict_churn(["C1"])
    assert error.value.retryable is True
    assert cache.size == 0

    predictions = await predictor.predict_churn(["C1"])
    assert predictions[0].churn_label == "Will Churn"
    assert cache.size == 1


async def test_predict_churn_rejects_invalid_model_output() -> None:
    client = RecordingChurnClient()
    client.invalid_probability = True
    predictor = ChurnPredictor(FakeCustomerFetcher(), client)

    with pytest.raises(ChurnPredictionError, match="invalid probability"):
        await predictor.predict_churn(["C1"])


async def test_cache_repeats_once_and_invalidates_on_data_or_model_change() -> None:
    client = RecordingChurnClient()
    fetcher = FakeCustomerFetcher()
    cache = PredictionCache[ChurnPrediction]()
    config = ChurnModelConfig()
    predictor = ChurnPredictor(fetcher, client, config=config, cache=cache)

    await predictor.predict_churn(["C1"])
    await predictor.predict_churn(["C1"])
    assert len(client.inputs) == 1
    assert cache.hits == 1

    fetcher.customers["C1"]["latest_total_bill_amount"] = 90.0
    await predictor.predict_churn(["C1"])
    assert client.inputs[-1] == [[90.0, 0.0]]

    config.model_version = "2"
    await predictor.predict_churn(["C1"])
    assert len(client.inputs) == 3
