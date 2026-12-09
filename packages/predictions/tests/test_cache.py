"""The prediction cache: warm-hit, TTL, version, isolation, client lifecycle.

Cache unit tests drive ``PredictionCache`` directly (mocked clock, small
bounds); the integration tests drive the real tool functions with spy mocks
counting model-endpoint and data-fetch calls — a warm hit performs zero of
each — plus the client-factory instrumentation across a batch run.
"""

from __future__ import annotations

import pytest
from _fixtures import (
    CHURN_CUSTOMER_1,
    CHURN_CUSTOMER_2,
    CHURN_INFER_PATH,
    QOE_PREDICT_PATH,
    RECORDED_QOE_RESPONSE,
    SHARED_CUSTOMER,
    ClientFactorySpy,
    FakeClock,
    ModelEndpointMock,
    bulk_churn_customers,
    prediction_state,  # noqa: F401  (autouse fixture)
    recorded_response,
    seeded_service,
    start_test_runtime,
    v2_positive_probabilities,
)

from predictions import ChurnPrediction, QoePrediction, predict_churn, predict_qoe
from predictions import runtime as prediction_runtime
from predictions.cache import PredictionCache


def _churn_result(customer_id: str, probability: float) -> ChurnPrediction:
    return ChurnPrediction(
        customer_id=customer_id,
        status="ok",
        label="Will Churn" if probability >= 0.5 else "Will Not Churn",
        churn_probability=probability,
        error=None,
    )


# -- unit: the cache itself ------------------------------------------------------


def test_hit_miss_and_non_destructive_read() -> None:
    """A hit leaves the entry retrievable; a miss returns None."""
    cache = PredictionCache(ttl_seconds=100.0, max_entries=10, clock=FakeClock())
    result = _churn_result("C-1", 0.25)
    cache.put("predict_churn", "C-1", "1", result)

    assert cache.get("predict_churn", "C-1", "1") is result
    assert cache.get_as("predict_churn", "C-1", "1", ChurnPrediction) is result
    assert cache.get("predict_churn", "C-2", "1") is None
    assert cache.get("predict_churn", "C-1", "1") is result


def test_ttl_expiry_with_mocked_clock() -> None:
    """An entry past the TTL is a miss — never a stale prediction."""
    clock = FakeClock()
    cache = PredictionCache(ttl_seconds=100.0, max_entries=10, clock=clock)
    cache.put("predict_churn", "C-1", "1", _churn_result("C-1", 0.25))

    clock.advance(100.0)
    assert cache.get("predict_churn", "C-1", "1") is None


def test_bound_eviction_is_lru() -> None:
    """Beyond the bound the least-recently-used entry is evicted."""
    clock = FakeClock()
    cache = PredictionCache(ttl_seconds=100.0, max_entries=2, clock=clock)
    first = _churn_result("C-1", 0.1)
    second = _churn_result("C-2", 0.2)
    third = _churn_result("C-3", 0.3)
    cache.put("predict_churn", "C-1", "1", first)
    cache.put("predict_churn", "C-2", "1", second)
    assert cache.get("predict_churn", "C-1", "1") is first  # touch C-1

    cache.put("predict_churn", "C-3", "1", third)

    assert cache.get("predict_churn", "C-2", "1") is None
    assert cache.get("predict_churn", "C-1", "1") is first
    assert cache.get("predict_churn", "C-3", "1") is third


def test_model_serving_version_is_part_of_the_key() -> None:
    """A version bump misses — the next call hits the model endpoint again."""
    cache = PredictionCache(ttl_seconds=100.0, max_entries=10, clock=FakeClock())
    cache.put("predict_churn", "C-1", "1", _churn_result("C-1", 0.25))

    assert cache.get("predict_churn", "C-1", "2") is None


def test_tool_name_isolates_results() -> None:
    """Keys carry the tool name, so models never cross-contaminate."""
    cache = PredictionCache(ttl_seconds=100.0, max_entries=10, clock=FakeClock())
    cache.put("predict_churn", "C-1", "1", _churn_result("C-1", 0.25))

    assert cache.get("predict_qoe", "C-1", "1") is None
    assert cache.get_as("predict_qoe", "C-1", "1", QoePrediction) is None


# -- integration: the tools through the real runtime ----------------------------


async def test_second_call_served_from_cache_with_zero_additional_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same customer predicted twice: endpoint and data-fetch each called once."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.188]))
    service = seeded_service([CHURN_CUSTOMER_1])
    await start_test_runtime(monkeypatch, mock, service=service)

    first = await predict_churn(["CUST-CHURN-1"])
    second = await predict_churn(["CUST-CHURN-1"])

    assert mock.count(CHURN_INFER_PATH) == 1
    assert service.fetch_churn_features_calls == 1
    assert first == second


async def test_ttl_expiry_hits_the_model_endpoint_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the TTL the same customer hits the endpoint again (mocked clock)."""
    clock = FakeClock()
    prediction_runtime._CACHE = PredictionCache(ttl_seconds=100.0, max_entries=100, clock=clock)
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.188]))
    service = seeded_service([CHURN_CUSTOMER_1])
    await start_test_runtime(monkeypatch, mock, service=service)

    await predict_churn(["CUST-CHURN-1"])
    clock.advance(101.0)
    await predict_churn(["CUST-CHURN-1"])

    assert mock.count(CHURN_INFER_PATH) == 2


async def test_model_serving_version_bump_hits_the_model_endpoint_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A MODEL_SERVING_VERSION change invalidates cached predictions."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.188]))
    service = seeded_service([CHURN_CUSTOMER_1])
    await start_test_runtime(monkeypatch, mock, service=service, env={"MODEL_SERVING_VERSION": "1"})
    await predict_churn(["CUST-CHURN-1"])

    from predictions import stop_prediction_clients

    await stop_prediction_clients()
    await start_test_runtime(monkeypatch, mock, service=service, env={"MODEL_SERVING_VERSION": "2"})
    await predict_churn(["CUST-CHURN-1"])

    assert mock.count(CHURN_INFER_PATH) == 2


async def test_same_customer_on_two_models_stays_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same customer id on churn and QoE: each endpoint once, own labels."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.7907]))
    mock.route(QOE_PREDICT_PATH, recorded_response(RECORDED_QOE_RESPONSE))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([SHARED_CUSTOMER]))

    churn = await predict_churn(["CUST-SHARED"])
    qoe = await predict_qoe(["CUST-SHARED"])

    assert mock.count(CHURN_INFER_PATH) == 1
    assert mock.count(QOE_PREDICT_PATH) == 1
    assert churn[0].label == "Will Churn"
    assert churn[0].churn_probability == 0.7907
    assert qoe[0].qoe == 72.4
    assert qoe[0].satellites == 15


async def test_exactly_one_client_per_backend_with_explicit_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One client per model backend, built once with the settings timeout."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.5]))
    spy = ClientFactorySpy(mock.handler)
    service = seeded_service(bulk_churn_customers(300))
    await start_test_runtime(
        monkeypatch,
        mock,
        service=service,
        client_factory=spy,
        env={"PREDICTION_TIMEOUT_SECONDS": "12.5"},
    )

    results = await predict_churn([f"CUST-BULK-{index:04d}" for index in range(300)])

    assert len(results) == 300
    assert len(spy.timeouts) == 3
    assert set(spy.timeouts) == {12.5}


async def test_partial_cache_hit_fetches_only_the_misses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A partial hit fetches features and calls the endpoint only for misses."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.188]))
    service = seeded_service([CHURN_CUSTOMER_1, CHURN_CUSTOMER_2])
    await start_test_runtime(monkeypatch, mock, service=service)

    await predict_churn(["CUST-CHURN-1"])
    results = await predict_churn(["CUST-CHURN-1", "CUST-CHURN-2"])

    assert len(results) == 2
    assert mock.count(CHURN_INFER_PATH) == 2
    assert service.fetch_churn_features_calls == 2
    second_request = mock.bodies[1]
    assert second_request["inputs"][0]["shape"] == [1, 14]
