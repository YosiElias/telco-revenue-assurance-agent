"""KServe V2 wire models and the shared V2 transport path (private).

Churn and fraud are served KServe-native (``contracts/churn-inference.json``
and ``contracts/fraud-inference.json``): exactly one FP64 input tensor per
batch, exactly one requested ``predict_proba`` output, and the positive
class of row ``i`` at ``outputs[0].data[i*2+1]`` — the flat array is
``[P(0), P(1)]`` pairs, so naive per-row indexing returns negative-class
probabilities. Nothing here appears in a tool signature or result model;
swapping a serving backend changes only the per-tool module calling in.
"""

from __future__ import annotations

from typing import Literal

import httpx
import pydantic
from pydantic import BaseModel, Field

from common.errors import InternalError, UpstreamDependency, UpstreamUnavailableError
from predictions.http import json_body


class V2InputTensor(BaseModel):
    """The single input tensor: shape [N, n_features], flat row-major FP64."""

    name: Literal["predict_input"]
    shape: list[int]
    datatype: Literal["FP64"]
    data: list[float]


class V2RequestedOutput(BaseModel):
    """The tool always requests predict_proba (else hard labels come back)."""

    name: Literal["predict_proba"]


class V2InferRequest(BaseModel):
    """One V2 inference request body covering the whole batch."""

    inputs: list[V2InputTensor]
    outputs: list[V2RequestedOutput]


class V2OutputTensor(BaseModel):
    """The predict_proba output tensor; data is [P(0), P(1)] pairs per row."""

    name: Literal["predict_proba"]
    datatype: Literal["FP64"]
    shape: list[int]
    data: list[float]


class V2InferResponse(BaseModel):
    """One V2 inference response (extra tensor fields are ignored)."""

    outputs: list[V2OutputTensor] = Field(min_length=1)


def infer_route(model_route: str) -> str:
    """Build the V2 infer path (the route segment equals the ISVC name)."""
    return f"/v2/models/{model_route}/infer"


def build_v2_request(rows: list[list[float]]) -> V2InferRequest:
    """Flatten the batch rows into the single FP64 tensor request."""
    if not rows:
        raise InternalError("a V2 inference request requires at least one row")
    width = len(rows[0])
    return V2InferRequest(
        inputs=[
            V2InputTensor(
                name="predict_input",
                shape=[len(rows), width],
                datatype="FP64",
                data=[value for row in rows for value in row],
            )
        ],
        outputs=[V2RequestedOutput(name="predict_proba")],
    )


def parse_positive_probabilities(
    payload: object, *, row_count: int, dependency: UpstreamDependency, description: str
) -> list[float]:
    """Extract P(positive class) per row: data[i*2+1], validated end to end."""
    try:
        response = V2InferResponse.model_validate(payload)
    except pydantic.ValidationError as error:
        raise _malformed(dependency, description) from error
    data = response.outputs[0].data
    if len(data) != 2 * row_count:
        raise _malformed(dependency, description)
    probabilities = [data[index * 2 + 1] for index in range(row_count)]
    if any(not 0.0 <= probability <= 1.0 for probability in probabilities):
        raise _malformed(dependency, description)
    return probabilities


async def post_v2_infer(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    model_route: str,
    rows: list[list[float]],
    dependency: UpstreamDependency,
    description: str,
) -> list[float]:
    """One V2 infer call for the batch; returns per-row positive probabilities.

    Availability failures (unreachable endpoint, timeout at
    ``PREDICTION_TIMEOUT_SECONDS``, unexpected non-200, malformed body) fail
    loudly as ``UpstreamUnavailableError`` — never a silent bypass.
    """
    request = build_v2_request(rows)
    url = f"{base_url.rstrip('/')}{infer_route(model_route)}"
    try:
        response = await client.post(url, json=request.model_dump())
    except httpx.TimeoutException as error:
        raise UpstreamUnavailableError(
            dependency, f"{description} model request timed out"
        ) from error
    except httpx.HTTPError as error:
        raise UpstreamUnavailableError(
            dependency, f"{description} model endpoint unreachable"
        ) from error
    if response.status_code != 200:
        raise UpstreamUnavailableError(
            dependency,
            f"{description} model inference returned HTTP {response.status_code}",
        )
    payload = json_body(response, dependency=dependency, description=description)
    return parse_positive_probabilities(
        payload, row_count=len(rows), dependency=dependency, description=description
    )


def _malformed(dependency: UpstreamDependency, description: str) -> UpstreamUnavailableError:
    return UpstreamUnavailableError(
        dependency, f"{description} model returned a malformed inference response"
    )
