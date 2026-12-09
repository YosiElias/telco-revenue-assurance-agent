"""predict_churn against recorded KServe V2 fixtures (protocol hiding).

The churn contract's examples are the recorded fixtures: the [2, 14] request
built from two customers' latest-cycle rows, and the predict_proba response
whose positive class sits at data[i*2+1]. Every test drives the real tool
through the mocked transport; the domain results carry no protocol detail.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from _fixtures import (
    CHURN_CUSTOMER_1,
    CHURN_CUSTOMER_2,
    CHURN_INFER_PATH,
    RECORDED_CHURN_REQUEST,
    RECORDED_CHURN_RESPONSE,
    ModelEndpointMock,
    bulk_churn_customers,
    churn_features_record,
    prediction_state,  # noqa: F401  (autouse fixture)
    recorded_response,
    seeded_service,
    start_test_runtime,
    unreachable_endpoint,
)

from common.errors import UpstreamDependency, UpstreamUnavailableError
from predictions import ChurnPrediction, predict_churn
from predictions.churn import CHURN_FEATURE_NAMES, build_churn_row

_RECORD = churn_features_record(
    "CUST-CHURN-1",
    total_bill_amount=61.4,
    payment_status="Paid",
    primary_issue_type="Billing",
    support_channel="Chat",
    call_minutes=245.0,
    data_usage_gb=38.2,
    sms_count=120.0,
    internet_sessions=6.0,
    late_fee=0.0,
    discounts_applied=5.5,
    support_interaction_count=2.0,
    resolution_time_minutes=45.0,
    satisfaction_score=3.0,
    escalation_flag=0.0,
)

#: The record's full 14-feature row in features.json order.
_RECORDED_ROW = [
    245.0,
    38.2,
    120.0,
    6.0,
    61.4,
    0.0,
    0.0,
    5.5,
    2.0,
    0.7,
    45.0,
    3.0,
    0.0,
    0.5,
]


async def test_builds_the_recorded_v2_request_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wire request matches the contract's recorded example exactly."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, recorded_response(RECORDED_CHURN_RESPONSE))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([CHURN_CUSTOMER_1, CHURN_CUSTOMER_2])
    )
    results = await predict_churn(["CUST-CHURN-1", "CUST-CHURN-2"])

    assert len(results) == 2
    assert mock.count(CHURN_INFER_PATH) == 1
    assert mock.bodies[0] == RECORDED_CHURN_REQUEST
    assert str(mock.requests[0].url) == f"http://churn.test{CHURN_INFER_PATH}"


async def test_parses_the_recorded_response_into_domain_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recorded V2 response maps to the exact domain result objects."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, recorded_response(RECORDED_CHURN_RESPONSE))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service([CHURN_CUSTOMER_1, CHURN_CUSTOMER_2])
    )
    results = await predict_churn(["CUST-CHURN-1", "CUST-CHURN-2"])

    assert results == [
        ChurnPrediction(
            customer_id="CUST-CHURN-1",
            status="ok",
            label="Will Not Churn",
            churn_probability=0.188,
            error=None,
        ),
        ChurnPrediction(
            customer_id="CUST-CHURN-2",
            status="ok",
            label="Will Churn",
            churn_probability=0.7907,
            error=None,
        ),
    ]


@pytest.mark.parametrize(
    ("feature_names", "expected_row"),
    [
        (
            CHURN_FEATURE_NAMES,
            _RECORDED_ROW,
        ),
        (
            ("SupportChannel", "TotalBillAmount", "PaymentStatus", "PrimaryIssueType"),
            [0.5, 61.4, 0.0, 0.7],
        ),
        (
            ("TotalBillAmount", "UnheardColumn", "PaymentStatus"),
            [61.4, 0.0, 0.0],
        ),
    ],
)
def test_request_rows_follow_the_features_json_order(
    feature_names: Sequence[str], expected_row: list[float]
) -> None:
    """The row's column set and order match features.json exactly (fill 0)."""
    assert build_churn_row(_RECORD, feature_names) == expected_row


def test_dropped_and_ordinal_columns_in_the_built_row() -> None:
    """CustomerID and the date columns are absent; ordinal maps are applied."""
    row = build_churn_row(_RECORD, CHURN_FEATURE_NAMES)
    assert row == _RECORDED_ROW
    # The three ordinal-mapped columns sit at their features.json positions.
    assert row[CHURN_FEATURE_NAMES.index("PaymentStatus")] == 0.0
    assert row[CHURN_FEATURE_NAMES.index("PrimaryIssueType")] == 0.7
    assert row[CHURN_FEATURE_NAMES.index("SupportChannel")] == 0.5


def test_unmapped_categorical_value_fills_zero() -> None:
    """A value outside the source experiment's vocabulary fills 0."""
    record = _RECORD.model_copy(update={"PaymentStatus": "Deferred"})
    row = build_churn_row(record, CHURN_FEATURE_NAMES)
    assert row[CHURN_FEATURE_NAMES.index("PaymentStatus")] == 0.0
    assert row == _RECORDED_ROW


@pytest.mark.parametrize(
    ("canned_data", "expected_probabilities", "expected_labels"),
    [
        (
            [0.9, 0.1, 0.2, 0.8, 0.5, 0.5],
            [0.1, 0.8, 0.5],
            ["Will Not Churn", "Will Churn", "Will Churn"],
        ),
        (
            [0.0, 1.0, 0.99, 0.01],
            [1.0, 0.01],
            ["Will Churn", "Will Not Churn"],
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
    mock.route(CHURN_INFER_PATH, recorded_response(body))
    await start_test_runtime(
        monkeypatch, mock, service=seeded_service(bulk_churn_customers(len(expected_probabilities)))
    )
    customer_ids = [f"CUST-BULK-{index:04d}" for index in range(len(expected_probabilities))]
    results = await predict_churn(customer_ids)

    assert [result.churn_probability for result in results] == expected_probabilities
    assert [result.label for result in results] == expected_labels


async def test_non_200_response_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unexpected non-200 fails the whole call (UPSTREAM_UNAVAILABLE)."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, recorded_response({"error": "boom"}, status_code=500))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([CHURN_CUSTOMER_1]))
    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_churn(["CUST-CHURN-1"])
    assert excinfo.value.dependency == UpstreamDependency.CHURN_MODEL


async def test_connection_failure_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreachable endpoint fails the whole call (UPSTREAM_UNAVAILABLE)."""
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, unreachable_endpoint())
    await start_test_runtime(monkeypatch, mock, service=seeded_service([CHURN_CUSTOMER_1]))
    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_churn(["CUST-CHURN-1"])
    assert excinfo.value.dependency == UpstreamDependency.CHURN_MODEL


async def test_malformed_response_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 200 without the predict_proba shape fails loudly, never silently."""
    body = {
        "outputs": [{"name": "predict", "datatype": "FP64", "shape": [1, 2], "data": [0.1, 0.9]}]
    }
    mock = ModelEndpointMock()
    mock.route(CHURN_INFER_PATH, recorded_response(body))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([CHURN_CUSTOMER_1]))
    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_churn(["CUST-CHURN-1"])
    assert excinfo.value.dependency == UpstreamDependency.CHURN_MODEL
