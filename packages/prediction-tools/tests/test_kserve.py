from __future__ import annotations

import pytest

from telco_prediction.errors import InferenceError
from telco_prediction.kserve import KServeV2Client


async def test_kserve_client_builds_and_parses_v2_contract() -> None:
    captured: dict | None = None

    async def transport(payload: dict) -> dict:
        nonlocal captured
        captured = payload
        return {
            "model_name": "telco-churn",
            "outputs": [
                {
                    "name": "OUTPUT",
                    "shape": [2, 1],
                    "datatype": "FP32",
                    "data": [0.2, 0.8],
                }
            ],
        }

    client = KServeV2Client(
        "http://churn-predictor/v2/models/telco-churn/infer",
        "telco-churn",
        transport=transport,
    )
    result = await client.infer([[20.0, 0.0], [80.0, 1.0]])

    assert result == [[0.2], [0.8]]
    assert captured == {
        "inputs": [
            {
                "name": "INPUTS",
                "shape": [2, 2],
                "datatype": "FP32",
                "data": [20.0, 0.0, 80.0, 1.0],
            }
        ],
        "outputs": [{"name": "OUTPUT"}],
    }


@pytest.mark.parametrize(
    ("response", "message"),
    [
        ({"model_name": "other-model", "outputs": []}, "returned model"),
        ({"outputs": []}, "no outputs"),
        (
            {
                "outputs": [
                    {"name": "OUTPUT", "shape": [1, 1], "datatype": "FP64", "data": [0.5]}
                ]
            },
            "datatype mismatch",
        ),
        (
            {
                "outputs": [
                    {"name": "OUTPUT", "shape": [2, 1], "datatype": "FP32", "data": [0.5]}
                ]
            },
            "does not match 1 rows",
        ),
    ],
)
async def test_kserve_client_rejects_invalid_responses(response: dict, message: str) -> None:
    async def transport(_: dict) -> dict:
        return response

    client = KServeV2Client("http://churn/v2/models/churn/infer", "churn", transport=transport)
    with pytest.raises(InferenceError, match=message):
        await client.infer([[1.0, 2.0]])
