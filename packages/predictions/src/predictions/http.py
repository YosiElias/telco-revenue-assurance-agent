"""Shared httpx client construction and response decoding for model backends.

One ``httpx.AsyncClient`` per model backend (churn, fraud, qoe), each built
with the explicit ``PREDICTION_TIMEOUT_SECONDS`` timeout — never a client per
call, never httpx's implicit 5s default. The owning application's lifespan
drives the lifecycle (``start_prediction_clients`` /
``stop_prediction_clients`` in ``predictions.runtime``); ``create_model_client``
is the single construction seam, so tests can instrument how many clients
are built and with which timeout.
"""

from __future__ import annotations

import httpx

from common.errors import UpstreamDependency, UpstreamUnavailableError
from common.http import create_async_client


def create_model_client(timeout_seconds: float) -> httpx.AsyncClient:
    """Build one model-backend client under the shared policy."""
    return create_async_client(timeout_seconds=timeout_seconds)


def json_body(
    response: httpx.Response, *, dependency: UpstreamDependency, description: str
) -> object:
    """Decode a response body as JSON, mapping failures to loud 503 semantics."""
    try:
        payload: object = response.json()
    except ValueError as error:
        raise UpstreamUnavailableError(
            dependency, f"{description} model returned a non-JSON body"
        ) from error
    return payload
