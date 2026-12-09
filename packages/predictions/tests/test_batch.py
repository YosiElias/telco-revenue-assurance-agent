"""Batch semantics: order, error slots, chunking, availability failures.

Output length always equals input length, positions align with the input
list, per-item data failures (unknown ids, the QoE endpoint's defined 400
UNSEEN_CATEGORY_VALUE) occupy in-place error slots, availability failures
fail the whole tool call loudly, and inputs are chunked at MAX_BATCH_SIZE.
"""

from __future__ import annotations

import json

import httpx
import pytest
from _fixtures import (
    CHURN_CUSTOMER_1,
    CHURN_CUSTOMER_2,
    CHURN_INFER_PATH,
    FRAUD_INFER_PATH,
    QOE_CUSTOMER_1,
    QOE_CUSTOMER_2,
    QOE_CUSTOMER_UNSEEN,
    QOE_PREDICT_PATH,
    RECORDED_QOE_RESPONSE,
    RECORDED_QOE_UNSEEN_RESPONSE,
    ModelEndpointMock,
    bulk_churn_customers,
    prediction_state,  # noqa: F401  (autouse fixture)
    recorded_fraud_transaction,
    recorded_response,
    seeded_service,
    start_test_runtime,
    unreachable_endpoint,
    v2_positive_probabilities,
)

from common.errors import UpstreamDependency, UpstreamUnavailableError
from predictions import MAX_BATCH_SIZE, predict_churn, predict_fraud, predict_qoe


async def test_qoe_batch_with_one_failing_endpoint_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One 400 UNSEEN_CATEGORY_VALUE call: in-place slot, others untouched."""

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        if body["season"] == "Monsoon":
            return httpx.Response(400, json=RECORDED_QOE_UNSEEN_RESPONSE)
        return httpx.Response(200, json=RECORDED_QOE_RESPONSE)

    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, respond)
    await start_test_runtime(
        monkeypatch,
        mock,
        service=seeded_service([QOE_CUSTOMER_1, QOE_CUSTOMER_UNSEEN, QOE_CUSTOMER_2]),
    )

    results = await predict_qoe(["CUST-QOE-1", "CUST-QOE-BAD", "CUST-QOE-2"])

    assert len(results) == 3
    assert mock.count(QOE_PREDICT_PATH) == 3
    assert results[0].status == "ok"
    assert results[0].qoe == 72.4
    assert results[1].status == "error"
    assert "unseen season value 'Monsoon'" in (results[1].error or "")
    assert results[2].status == "ok"
    assert results[2].satellites == 15


async def test_unknown_customers_get_in_place_error_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown customer ids occupy aligned slots; known rows still score."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.188, 0.7907]))
    service = seeded_service([CHURN_CUSTOMER_1, CHURN_CUSTOMER_2])
    await start_test_runtime(monkeypatch, mock, service=service)

    results = await predict_churn(["CUST-CHURN-1", "CUST-NOPE", "CUST-CHURN-2"])

    assert len(results) == 3
    assert [result.customer_id for result in results] == [
        "CUST-CHURN-1",
        "CUST-NOPE",
        "CUST-CHURN-2",
    ]
    assert results[0].status == "ok"
    assert results[1].status == "error"
    assert results[1].label is None
    assert results[1].churn_probability is None
    assert "unknown customer id" in (results[1].error or "")
    assert results[2].status == "ok"
    assert service.fetch_churn_features_calls == 1
    assert mock.bodies[0]["inputs"][0]["shape"] == [2, 14]


async def test_unknown_transactions_get_in_place_error_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown transaction ids occupy aligned slots."""
    mock = ModelEndpointMock()
    mock.route(FRAUD_INFER_PATH, v2_positive_probabilities([0.0369]))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([], [recorded_fraud_transaction()])
    )

    results = await predict_fraud([1001, 999999])

    assert len(results) == 2
    assert results[0].status == "ok"
    assert results[0].transaction_id == 1001
    assert results[1].status == "error"
    assert results[1].label is None
    assert "unknown transaction id 999999" in (results[1].error or "")
    assert mock.bodies[0]["inputs"][0]["shape"] == [1, 12]


async def test_churn_availability_failure_fails_the_whole_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A churn endpoint availability failure is not an error slot."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, recorded_response({"error": "boom"}, status_code=500))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([CHURN_CUSTOMER_1, CHURN_CUSTOMER_2])
    )

    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_churn(["CUST-CHURN-1", "CUST-CHURN-2"])
    assert excinfo.value.dependency == UpstreamDependency.CHURN_MODEL


async def test_qoe_availability_failure_fails_the_whole_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A QoE endpoint availability failure fails the whole call loudly."""
    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, unreachable_endpoint())
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([QOE_CUSTOMER_1, QOE_CUSTOMER_2])
    )

    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_qoe(["CUST-QOE-1", "CUST-QOE-2"])
    assert excinfo.value.dependency == UpstreamDependency.QOE_MODEL


async def test_inputs_are_chunked_at_max_batch_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """257 inputs become one 256-row request and one 1-row request."""
    assert MAX_BATCH_SIZE == 256
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.5]))
    service = seeded_service(bulk_churn_customers(257))
    await start_test_runtime(monkeypatch, mock, service=service)

    customer_ids = [f"CUST-BULK-{index:04d}" for index in range(257)]
    results = await predict_churn(customer_ids)

    assert len(results) == 257
    assert [result.customer_id for result in results] == customer_ids
    assert mock.count(CHURN_INFER_PATH) == 2
    assert service.fetch_churn_features_calls == 2
    assert mock.bodies[0]["inputs"][0]["shape"] == [256, 14]
    assert mock.bodies[1]["inputs"][0]["shape"] == [1, 14]


async def test_duplicate_inputs_keep_position_alignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated ids in one batch score once and fill every position."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.188, 0.7907]))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([CHURN_CUSTOMER_1, CHURN_CUSTOMER_2])
    )

    results = await predict_churn(["CUST-CHURN-1", "CUST-CHURN-2", "CUST-CHURN-1"])

    assert len(results) == 3
    assert mock.bodies[0]["inputs"][0]["shape"] == [2, 14]
    assert results[0] == results[2]
    assert results[0].churn_probability == 0.188
    assert results[1].churn_probability == 0.7907


async def test_empty_input_returns_empty_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty batch is an empty list — no fetch, no endpoint call."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, v2_positive_probabilities([0.5]))
    service = seeded_service([CHURN_CUSTOMER_1])
    await start_test_runtime(monkeypatch, mock, service=service)

    assert await predict_churn([]) == []
    assert await predict_fraud([]) == []
    assert await predict_qoe([]) == []
    assert mock.requests == []
    assert service.fetch_churn_features_calls == 0
