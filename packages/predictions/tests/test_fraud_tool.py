"""predict_fraud against recorded KServe V2 fixtures (protocol hiding).

The fraud contract's examples are the recorded fixtures: the [1, 13] request
whose row maps 1:1 onto the 13-name features.json (get_dummies with
drop_first applied), and the predict_proba response whose positive class
sits at data[i*2+1]. The bare estimator scores positionally, so the
positional reindex parity is asserted directly.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from _fixtures import (
    FRAUD_INFER_PATH,
    RECORDED_FRAUD_REQUEST,
    RECORDED_FRAUD_RESPONSE,
    ModelEndpointMock,
    prediction_state,  # noqa: F401  (autouse fixture)
    recorded_fraud_transaction,
    recorded_response,
    seeded_service,
    start_test_runtime,
)

from common.errors import UpstreamDependency, UpstreamUnavailableError
from predictions import FraudPrediction, predict_fraud
from predictions.fraud import FRAUD_FEATURE_NAMES, build_fraud_row

_RECORDED_ROW = [12.5, 2.1, 4, 0, 1, 3.42, 0, 8.7, 12.1, 2.0, 3.31, 1, 0]


async def test_builds_the_recorded_v2_request_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wire request matches the contract's recorded [1, 13] example."""
    mock = ModelEndpointMock()
    mock.route(FRAUD_INFER_PATH, recorded_response(RECORDED_FRAUD_RESPONSE))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([], [recorded_fraud_transaction()])
    )
    results = await predict_fraud([1001])

    assert len(results) == 1
    assert mock.count(FRAUD_INFER_PATH) == 1
    assert mock.bodies[0] == RECORDED_FRAUD_REQUEST
    assert str(mock.requests[0].url) == f"http://fraud.test{FRAUD_INFER_PATH}"


async def test_parses_the_recorded_response_into_domain_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recorded V2 response maps to the exact domain result object."""
    mock = ModelEndpointMock()
    mock.route(FRAUD_INFER_PATH, recorded_response(RECORDED_FRAUD_RESPONSE))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([], [recorded_fraud_transaction()])
    )
    results = await predict_fraud([1001])

    assert results == [
        FraudPrediction(
            transaction_id=1001,
            customer_id="CUST-FRAUD-1",
            status="ok",
            label="Non-Fraud",
            fraud_probability=0.0369,
            error=None,
        )
    ]


@pytest.mark.parametrize(
    ("plan_type", "expected_row"),
    [
        ("Premium", _RECORDED_ROW),
        ("Standard", [12.5, 2.1, 4, 0, 1, 3.42, 0, 8.7, 12.1, 2.0, 3.31, 0, 1]),
        # The dropped-first category and unseen categories fill 0 in every
        # dummy column — exactly what get_dummies + reindex produce.
        ("Basic", [12.5, 2.1, 4, 0, 1, 3.42, 0, 8.7, 12.1, 2.0, 3.31, 0, 0]),
        ("Enterprise", [12.5, 2.1, 4, 0, 1, 3.42, 0, 8.7, 12.1, 2.0, 3.31, 0, 0]),
    ],
)
def test_get_dummies_reindex_parity(plan_type: str, expected_row: list[float]) -> None:
    """Plan_Type one-hot columns follow get_dummies(drop_first) semantics."""
    record = recorded_fraud_transaction().model_copy(update={"Plan_Type": plan_type})
    assert build_fraud_row(record, FRAUD_FEATURE_NAMES) == expected_row


@pytest.mark.parametrize(
    ("feature_names", "expected_row"),
    [
        (FRAUD_FEATURE_NAMES, _RECORDED_ROW),
        (
            ("Plan_Type_Standard", "Cost", "Plan_Type_Premium", "Sms_Count"),
            [0.0, 3.42, 1.0, 4.0],
        ),
        (("Cost", "UnheardColumn"), [3.42, 0.0]),
    ],
)
def test_positional_reindex_follows_the_features_json_order(
    feature_names: Sequence[str], expected_row: list[float]
) -> None:
    """The row's column set and order match features.json exactly (fill 0)."""
    record = recorded_fraud_transaction()
    assert build_fraud_row(record, feature_names) == expected_row


@pytest.mark.parametrize(
    ("canned_data", "expected_probabilities", "expected_labels"),
    [
        (
            [0.9, 0.1, 0.2, 0.8],
            [0.1, 0.8],
            ["Non-Fraud", "Fraud"],
        ),
        (
            [0.5, 0.5, 0.99, 0.01, 0.0, 1.0],
            [0.5, 0.01, 1.0],
            ["Fraud", "Non-Fraud", "Fraud"],
        ),
    ],
)
async def test_positive_class_probability_extracted_per_row(
    monkeypatch: pytest.MonkeyPatch,
    canned_data: list[float],
    expected_probabilities: list[float],
    expected_labels: list[str],
) -> None:
    """The extracted score equals data[i*2+1] for every row; label at >= 0.5."""
    body = {
        "outputs": [
            {
                "name": "predict_proba",
                "datatype": "FP64",
                "shape": [len(expected_probabilities), 2],
                "data": canned_data,
            }
        ]
    }
    mock = ModelEndpointMock()
    mock.route(FRAUD_INFER_PATH, recorded_response(body))
    transaction_ids = list(range(2000, 2000 + len(expected_probabilities)))
    transactions = [
        recorded_fraud_transaction(transaction_id) for transaction_id in transaction_ids
    ]
    await start_test_runtime(monkeypatch, mock, service=seeded_service([], transactions))
    results = await predict_fraud(transaction_ids)

    assert [result.fraud_probability for result in results] == expected_probabilities
    assert [result.label for result in results] == expected_labels


async def test_non_200_response_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unexpected non-200 fails the whole call (UPSTREAM_UNAVAILABLE)."""
    mock = ModelEndpointMock()
    mock.route(FRAUD_INFER_PATH, recorded_response({"error": "boom"}, status_code=500))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([], [recorded_fraud_transaction()])
    )
    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_fraud([1001])
    assert excinfo.value.dependency == UpstreamDependency.FRAUD_MODEL
