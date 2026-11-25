from __future__ import annotations

import pytest

from telco_data_store.fetch import CustomerDataResult
from telco_prediction.cache import PredictionCache
from telco_prediction.errors import FraudPredictionError, InferenceError
from telco_prediction.fraud import FraudModelConfig, FraudPrediction, FraudPredictor


class RecordingFraudClient:
    def __init__(self) -> None:
        self.inputs: list[list[list[float]]] = []
        self.datatypes: list[str] = []
        self.fail_next = False
        self.invalid_probability = False
        self.two_class_output = False

    async def infer(self, inputs, *, datatype: str = "FP32"):
        if self.fail_next:
            self.fail_next = False
            raise InferenceError("upstream unavailable", retryable=True)
        self.inputs.append([list(row) for row in inputs])
        self.datatypes.append(datatype)
        if self.invalid_probability:
            return [[1.5] for _ in inputs]
        if self.two_class_output:
            return [[0.9, 0.1] for _ in inputs]
        return [[0.1], [0.9], [0.4]][: len(inputs)]


class FakeTransactionFetcher:
    def __init__(self) -> None:
        self.transactions = {
            "C1": [
                {
                    "transaction_id": "rafm-000000001",
                    "customer_id": "C1",
                    "plan_type": "prepaid",
                    "call_duration": 10.0,
                    "data_usage": 1.5,
                    "sms_count": 2,
                    "roaming_indicator": True,
                    "mobile_wallet_use": False,
                    "cost": 2.5,
                    "cellular_location_distance": 3.0,
                    "personal_pin_used": False,
                    "avg_call_duration": 12.0,
                    "avg_data_usage": 1.7,
                    "avg_cost": 2.7,
                },
                {
                    "transaction_id": "rafm-000000002",
                    "customer_id": "C1",
                    "plan_type": "prepaid",
                    "call_duration": 20.0,
                    "data_usage": 2.5,
                    "sms_count": 3,
                    "roaming_indicator": False,
                    "mobile_wallet_use": True,
                    "cost": 3.5,
                    "cellular_location_distance": 4.0,
                    "personal_pin_used": True,
                    "avg_call_duration": 22.0,
                    "avg_data_usage": 2.7,
                    "avg_cost": 3.7,
                },
            ],
            "C2": [
                {
                    "transaction_id": "rafm-000000003",
                    "customer_id": "C2",
                    "plan_type": "postpaid",
                    "call_duration": 30.0,
                    "data_usage": 3.5,
                    "sms_count": 4,
                    "roaming_indicator": True,
                    "mobile_wallet_use": True,
                    "cost": 4.5,
                    "cellular_location_distance": 5.0,
                    "personal_pin_used": False,
                    "avg_call_duration": 32.0,
                    "avg_data_usage": 3.7,
                    "avg_cost": 4.7,
                },
            ],
        }
        self.requested_fields: tuple[str, ...] | None = None

    async def fetch_customer_data(self, customer_ids, fields=None):
        self.requested_fields = tuple(fields) if fields is not None else None
        return CustomerDataResult(
            transactions=[
                transaction
                for customer_id in customer_ids
                for transaction in self.transactions.get(customer_id, [])
            ]
        )


class FailingTransactionFetcher:
    async def fetch_customer_data(self, customer_ids, fields=None):
        raise RuntimeError("database unavailable")


class BrokenFraudClient:
    def __init__(self, mode: str) -> None:
        self.mode = mode

    async def infer(self, inputs, *, datatype: str = "FP32"):
        if self.mode == "generic":
            raise RuntimeError("connection reset")
        if self.mode == "short":
            return []
        if self.mode == "wide":
            return [[0.1, 0.2, 0.3] for _ in inputs]
        if self.mode == "text":
            return [["Fraud"] for _ in inputs]
        raise AssertionError(f"unknown mode: {self.mode}")


async def test_predict_fraud_scores_each_transaction_for_selected_customer() -> None:
    client = RecordingFraudClient()
    fetcher = FakeTransactionFetcher()
    predictor = FraudPredictor(fetcher, client, cache=PredictionCache[FraudPrediction]())

    predictions = await predictor.predict_fraud(["UNKNOWN", "C1", "C1"])

    assert [
        (prediction.transaction_id, prediction.customer_id, prediction.fraud_label)
        for prediction in predictions
    ] == [
        ("rafm-000000001", "C1", "Non-Fraud"),
        ("rafm-000000002", "C1", "Fraud"),
    ]
    assert [prediction.probability for prediction in predictions] == [0.1, 0.9]
    assert client.datatypes == ["FP32"]
    assert client.inputs == [
        [
            [
                0.0,
                10.0,
                1.5,
                2.0,
                1.0,
                0.0,
                2.5,
                3.0,
                0.0,
                12.0,
                1.7,
                2.7,
            ],
            [
                0.0,
                20.0,
                2.5,
                3.0,
                0.0,
                1.0,
                3.5,
                4.0,
                1.0,
                22.0,
                2.7,
                3.7,
            ],
        ]
    ]
    assert fetcher.requested_fields == (
        "transaction_id",
        "customer_id",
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


async def test_predict_fraud_returns_nothing_for_empty_input() -> None:
    predictor = FraudPredictor(FakeTransactionFetcher(), RecordingFraudClient())

    assert await predictor.predict_fraud([]) == []


async def test_predict_fraud_wraps_fetch_failures() -> None:
    predictor = FraudPredictor(FailingTransactionFetcher(), RecordingFraudClient())

    with pytest.raises(FraudPredictionError, match="database unavailable") as error:
        await predictor.predict_fraud(["C1"])
    assert error.value.retryable is True


async def test_predict_fraud_batches_caches_and_handles_failure() -> None:
    client = RecordingFraudClient()
    fetcher = FakeTransactionFetcher()
    cache = PredictionCache[FraudPrediction]()
    predictor = FraudPredictor(fetcher, client, cache=cache)

    first = await predictor.predict_fraud(["C1", "C2"])
    second = await predictor.predict_fraud(["C1", "C2"])
    assert len(first) == 3
    assert second == first
    assert len(client.inputs) == 1
    assert cache.hits == 3

    fetcher.transactions["C3"] = [
        {
            "transaction_id": "rafm-000000004",
            "customer_id": "C3",
            "plan_type": "postpaid",
            "call_duration": 40.0,
            "data_usage": 4.5,
            "sms_count": 5,
            "roaming_indicator": False,
            "mobile_wallet_use": False,
            "cost": 5.5,
            "cellular_location_distance": 6.0,
            "personal_pin_used": True,
            "avg_call_duration": 42.0,
            "avg_data_usage": 4.7,
            "avg_cost": 5.7,
        }
    ]
    client.fail_next = True
    with pytest.raises(FraudPredictionError, match="upstream unavailable") as error:
        await predictor.predict_fraud(["C1", "C2", "C3"])
    assert error.value.retryable is True
    assert cache.size == 3

    predictions = await predictor.predict_fraud(["C1", "C2", "C3"])
    assert predictions[-1].transaction_id == "rafm-000000004"
    assert predictions[-1].fraud_label == "Non-Fraud"
    assert cache.size == 4


async def test_predict_fraud_rejects_invalid_model_output() -> None:
    client = RecordingFraudClient()
    client.invalid_probability = True
    predictor = FraudPredictor(FakeTransactionFetcher(), client)

    with pytest.raises(FraudPredictionError, match="invalid probability"):
        await predictor.predict_fraud(["C1"])


@pytest.mark.parametrize(
    ("mode", "message", "retryable"),
    [
        ("generic", "connection reset", True),
        ("short", "returned 0 predictions for 2 transactions", False),
        ("wide", "returned 3 values per transaction", False),
        ("text", "non-numeric prediction", False),
    ],
)
async def test_predict_fraud_rejects_invalid_inference_responses(
    mode: str,
    message: str,
    retryable: bool,
) -> None:
    predictor = FraudPredictor(FakeTransactionFetcher(), BrokenFraudClient(mode))

    with pytest.raises(FraudPredictionError, match=message) as error:
        await predictor.predict_fraud(["C1"])
    assert error.value.retryable is retryable


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ({"plan_type": "unknown"}, "plan_type has no configured fraud encoding"),
        ({"cost": "not-a-number"}, "cost must be numeric"),
        ({"cost": float("nan")}, "fraud features must be finite numbers"),
        ({"roaming_indicator": "yes"}, "roaming_indicator must be a boolean"),
    ],
)
async def test_predict_fraud_rejects_invalid_features(
    mutation: dict[str, object], message: str
) -> None:
    fetcher = FakeTransactionFetcher()
    fetcher.transactions["C1"][0].update(mutation)
    predictor = FraudPredictor(fetcher, RecordingFraudClient())

    with pytest.raises(FraudPredictionError, match=message) as error:
        await predictor.predict_fraud(["C1"])
    assert error.value.retryable is False


async def test_predict_fraud_rejects_unsupported_feature_contract() -> None:
    config = FraudModelConfig(feature_names=("cost",))
    predictor = FraudPredictor(
        FakeTransactionFetcher(), RecordingFraudClient(), config=config
    )

    with pytest.raises(FraudPredictionError, match="unsupported fraud feature contract"):
        await predictor.predict_fraud(["C1"])


async def test_predict_fraud_accepts_positive_class_distribution() -> None:
    client = RecordingFraudClient()
    client.two_class_output = True
    predictor = FraudPredictor(FakeTransactionFetcher(), client)

    predictions = await predictor.predict_fraud(["C1"])

    assert [prediction.fraud_label for prediction in predictions] == [
        "Non-Fraud",
        "Non-Fraud",
    ]


async def test_fraud_cache_invalidates_on_transaction_or_model_change() -> None:
    client = RecordingFraudClient()
    fetcher = FakeTransactionFetcher()
    cache = PredictionCache[FraudPrediction]()
    config = FraudModelConfig()
    predictor = FraudPredictor(fetcher, client, config=config, cache=cache)

    await predictor.predict_fraud(["C1"])
    await predictor.predict_fraud(["C1"])
    assert len(client.inputs) == 1

    fetcher.transactions["C1"][0]["cost"] = 7.5
    await predictor.predict_fraud(["C1"])
    assert len(client.inputs) == 2
    assert client.inputs[-1][0][6] == 7.5

    config.model_version = "2"
    await predictor.predict_fraud(["C1"])
    assert len(client.inputs) == 3
