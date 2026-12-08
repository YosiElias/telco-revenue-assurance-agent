"""predict_qoe against recorded Flask /predict fixtures (protocol hiding).

The QoE contract's examples are the recorded fixtures: the four-key request
payload {latitude, longitude, season, weather} sent per location, the
key-for-key 200 response {qoe, satellites, download, upload, latency}, and
the defined 400 UNSEEN_CATEGORY_VALUE body. Every test drives the real tool
through the mocked transport; the domain results carry no protocol detail.
"""

from __future__ import annotations

import pytest
from _fixtures import (
    QOE_CUSTOMER_1,
    QOE_CUSTOMER_UNSEEN,
    QOE_PREDICT_PATH,
    RECORDED_QOE_REQUEST,
    RECORDED_QOE_RESPONSE,
    RECORDED_QOE_UNSEEN_RESPONSE,
    ModelEndpointMock,
    prediction_state,  # noqa: F401  (autouse fixture)
    recorded_response,
    seeded_service,
    start_test_runtime,
    unreachable_endpoint,
)

from common.errors import UpstreamDependency, UpstreamUnavailableError
from predictions import QoePrediction, predict_qoe


async def test_sends_exactly_the_four_location_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Flask payload is key-for-key the recorded request — nothing else."""
    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, recorded_response(RECORDED_QOE_RESPONSE))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([QOE_CUSTOMER_1]))
    results = await predict_qoe(["CUST-QOE-1"])

    assert len(results) == 1
    assert mock.count(QOE_PREDICT_PATH) == 1
    assert mock.bodies[0] == RECORDED_QOE_REQUEST
    assert set(mock.bodies[0]) == {"latitude", "longitude", "season", "weather"}
    assert str(mock.requests[0].url) == f"http://qoe.test{QOE_PREDICT_PATH}"


async def test_parses_the_recorded_response_into_domain_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recorded Flask response maps to the exact domain result object."""
    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, recorded_response(RECORDED_QOE_RESPONSE))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([QOE_CUSTOMER_1]))
    results = await predict_qoe(["CUST-QOE-1"])

    assert results == [
        QoePrediction(
            customer_id="CUST-QOE-1",
            status="ok",
            qoe=72.4,
            satellites=15,
            download=142.8,
            upload=12.6,
            latency=41.2,
            error=None,
        )
    ]


async def test_unseen_category_value_is_a_per_item_error_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The defined 400 UNSEEN_CATEGORY_VALUE is error data, not a 503."""
    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, recorded_response(RECORDED_QOE_UNSEEN_RESPONSE, status_code=400))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([QOE_CUSTOMER_UNSEEN]))
    results = await predict_qoe(["CUST-QOE-BAD"])

    assert len(results) == 1
    result = results[0]
    assert result.status == "error"
    assert result.qoe is None
    assert result.satellites is None
    assert result.download is None
    assert result.upload is None
    assert result.latency is None
    assert "unseen season value 'Monsoon'" in (result.error or "")
    assert "Spring" in (result.error or "")


async def test_unexpected_400_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 400 that is not the defined unseen-value body fails the whole call."""
    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, recorded_response({"error": "other"}, status_code=400))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([QOE_CUSTOMER_1]))
    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_qoe(["CUST-QOE-1"])
    assert excinfo.value.dependency == UpstreamDependency.QOE_MODEL


async def test_non_200_response_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unexpected non-200 fails the whole call (UPSTREAM_UNAVAILABLE)."""
    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, recorded_response({"error": "boom"}, status_code=503))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([QOE_CUSTOMER_1]))
    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_qoe(["CUST-QOE-1"])
    assert excinfo.value.dependency == UpstreamDependency.QOE_MODEL


async def test_connection_failure_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreachable endpoint fails the whole call (UPSTREAM_UNAVAILABLE)."""
    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, unreachable_endpoint())
    await start_test_runtime(monkeypatch, mock, service=seeded_service([QOE_CUSTOMER_1]))
    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_qoe(["CUST-QOE-1"])
    assert excinfo.value.dependency == UpstreamDependency.QOE_MODEL


async def test_malformed_200_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 200 missing the Flask schema's keys fails loudly, never silently."""
    mock = ModelEndpointMock()
    mock.route(QOE_PREDICT_PATH, recorded_response({"qoe": 72.4}))
    await start_test_runtime(monkeypatch, mock, service=seeded_service([QOE_CUSTOMER_1]))
    with pytest.raises(UpstreamUnavailableError) as excinfo:
        await predict_qoe(["CUST-QOE-1"])
    assert excinfo.value.dependency == UpstreamDependency.QOE_MODEL
