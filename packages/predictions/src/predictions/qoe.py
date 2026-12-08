"""predict_qoe: the QoE tool over the Flask /predict endpoint.

One private transport path per the pinned approach: cache check -> fetch
customer locations via data-api -> build the four-key Flask payload ->
endpoint -> parse -> cache store. The endpoint takes exactly one location
per request, so a chunk fans its misses out concurrently — the request path
is stateless and fan-out-safe. The endpoint's defined 400
``UNSEEN_CATEGORY_VALUE`` is per-item error data (a data-generation
vocabulary bug), never an availability failure; every other failure fails
the whole tool call loudly.
"""

from __future__ import annotations

import asyncio
from typing import Literal

import httpx
import pydantic
from pydantic import BaseModel

from common.errors import UpstreamDependency, UpstreamUnavailableError
from data import CustomerLocationRecord
from predictions.http import json_body
from predictions.models import MAX_BATCH_SIZE, QoePrediction
from predictions.runtime import (
    PredictionRuntime,
    current_runtime,
    fetch_via_data_service,
    fill_slots,
    finalize_slots,
    plan_unique_inputs,
    serve_cached,
)

#: The QoE predictor's Flask route on the predictor Service.
QOE_PREDICT_PATH = "/predict"


class _QoeWireResponse(BaseModel):
    """The 200 body, key-for-key with the experiment's schema."""

    qoe: float
    satellites: int
    download: float
    upload: float
    latency: float


class _UnseenValueBody(BaseModel):
    code: Literal["UNSEEN_CATEGORY_VALUE"]
    field: Literal["season", "weather"]
    value: str
    allowed: list[str]


class _UnseenValueError(BaseModel):
    error: _UnseenValueBody


async def predict_qoe(customer_ids: list[str]) -> list[QoePrediction]:
    """Per-customer QoE prediction at the customer's location.

    Input: customer IDs. Output: position-aligned with the input list; one
    QoePrediction per input customer id, in input order; unknown customers
    and unseen season/weather values occupy in-place error slots. Inputs are
    chunked at MAX_BATCH_SIZE; one Flask /predict request per location.
    """
    runtime = current_runtime()
    results: list[QoePrediction] = []
    for start in range(0, len(customer_ids), MAX_BATCH_SIZE):
        chunk = customer_ids[start : start + MAX_BATCH_SIZE]
        results.extend(await _predict_qoe_chunk(runtime, chunk))
    return results


async def _predict_qoe_chunk(
    runtime: PredictionRuntime, customer_ids: list[str]
) -> list[QoePrediction]:
    unique_ids, positions = plan_unique_inputs(customer_ids)
    slots: list[QoePrediction | None] = [None] * len(customer_ids)
    version = runtime.settings.model_serving_version
    misses = serve_cached(
        runtime.cache,
        tool_name="predict_qoe",
        version=version,
        unique_ids=unique_ids,
        positions=positions,
        slots=slots,
        result_type=QoePrediction,
    )
    if misses:
        locations = await fetch_via_data_service(
            lambda service: service.fetch_customer_locations(misses)
        )
        locations_by_id = {location.CustomerID: location for location in locations}
        pending: list[tuple[str, CustomerLocationRecord]] = []
        for customer_id in misses:
            location = locations_by_id.get(customer_id)
            if location is None:
                fill_slots(slots, positions, customer_id, _unknown_customer(customer_id))
                continue
            pending.append((customer_id, location))
        if pending:
            outcomes = await asyncio.gather(
                *[_predict_location(runtime, location) for _, location in pending],
                return_exceptions=True,
            )
            for (customer_id, _), outcome in zip(pending, outcomes, strict=True):
                if isinstance(outcome, BaseException):
                    raise outcome
                runtime.cache.put("predict_qoe", customer_id, version, outcome)
                fill_slots(slots, positions, customer_id, outcome)
    return finalize_slots(slots)


async def _predict_location(
    runtime: PredictionRuntime, location: CustomerLocationRecord
) -> QoePrediction:
    """One Flask /predict request; only UpstreamUnavailableError escapes."""
    payload = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "season": location.season,
        "weather": location.weather,
    }
    url = f"{runtime.settings.qoe_inference_url.rstrip('/')}{QOE_PREDICT_PATH}"
    try:
        response = await runtime.clients.qoe.post(url, json=payload)
    except httpx.TimeoutException as error:
        raise UpstreamUnavailableError(
            UpstreamDependency.QOE_MODEL, "qoe model request timed out"
        ) from error
    except httpx.HTTPError as error:
        raise UpstreamUnavailableError(
            UpstreamDependency.QOE_MODEL, "qoe model endpoint unreachable"
        ) from error
    if response.status_code == 400:
        return _unseen_value_slot(location.CustomerID, response)
    if response.status_code != 200:
        raise UpstreamUnavailableError(
            UpstreamDependency.QOE_MODEL,
            f"qoe model inference returned HTTP {response.status_code}",
        )
    parsed = _parse_qoe_response(response)
    return QoePrediction(
        customer_id=location.CustomerID,
        status="ok",
        qoe=parsed.qoe,
        satellites=parsed.satellites,
        download=parsed.download,
        upload=parsed.upload,
        latency=parsed.latency,
        error=None,
    )


def _unseen_value_slot(customer_id: str, response: httpx.Response) -> QoePrediction:
    """Map the defined 400 UNSEEN_CATEGORY_VALUE to a per-item error slot."""
    payload = json_body(response, dependency=UpstreamDependency.QOE_MODEL, description="qoe")
    try:
        parsed = _UnseenValueError.model_validate(payload)
    except pydantic.ValidationError as error:
        raise UpstreamUnavailableError(
            UpstreamDependency.QOE_MODEL, "qoe model returned an unexpected 400 response"
        ) from error
    detail = parsed.error
    allowed = ", ".join(sorted(detail.allowed))
    return QoePrediction(
        customer_id=customer_id,
        status="error",
        qoe=None,
        satellites=None,
        download=None,
        upload=None,
        latency=None,
        error=f"unseen {detail.field} value {detail.value!r} (allowed: {allowed})",
    )


def _parse_qoe_response(response: httpx.Response) -> _QoeWireResponse:
    payload = json_body(response, dependency=UpstreamDependency.QOE_MODEL, description="qoe")
    try:
        return _QoeWireResponse.model_validate(payload)
    except pydantic.ValidationError as error:
        raise UpstreamUnavailableError(
            UpstreamDependency.QOE_MODEL,
            "qoe model returned a malformed inference response",
        ) from error


def _unknown_customer(customer_id: str) -> QoePrediction:
    return QoePrediction(
        customer_id=customer_id,
        status="error",
        qoe=None,
        satellites=None,
        download=None,
        upload=None,
        latency=None,
        error=f"unknown customer id {customer_id!r}",
    )
