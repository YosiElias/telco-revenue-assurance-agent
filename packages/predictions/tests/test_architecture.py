"""Architecture invariants of the prediction tools.

The repo scan pins protocol hiding: no model endpoint URLs or
serving-protocol details in application code outside ``packages/predictions``
(chart values excepted — chart/ is not application code), and no cache
imports in a consumer. The protocol and signature tests pin the fake and
the real tools to the frozen ``PredictionTools`` surface.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import get_type_hints

import pytest

from predictions import (
    ChurnPrediction,
    FakePredictionTools,
    FraudPrediction,
    PredictionTools,
    QoePrediction,
    predict_churn,
    predict_fraud,
    predict_qoe,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
PREDICTIONS_PACKAGE = REPO_ROOT / "packages" / "predictions"

#: Endpoint names, V2/Flask wire vocabulary, serving artifacts, and the cache.
FORBIDDEN_OUTSIDE_PREDICTIONS = (
    "churn-lgbm",
    "fraud-rf",
    "qoe-starlink",
    "/v2/models/",
    "predict_proba",
    "predict_input",
    "FP64",
    "features.json",
    "PredictionCache",
    "predictions.cache",
)


def _application_files() -> list[Path]:
    """Application source files (packages/*/src) outside this package.

    Test files are outside the scan: they are not application code, and the
    frozen ``packages/common`` settings test legitimately quotes an example
    endpoint URL as a value. Chart values are excepted by the contract
    itself (chart/ holds the deployment configuration).
    """
    files: list[Path] = []
    for package_dir in sorted((REPO_ROOT / "packages").iterdir()):
        src_dir = package_dir / "src"
        if not src_dir.is_dir():
            continue
        for path in sorted(src_dir.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix not in {".py", ".ts", ".tsx"}:
                continue
            if path.is_relative_to(PREDICTIONS_PACKAGE):
                continue
            if any(part in {"node_modules", "__pycache__"} for part in path.parts):
                continue
            files.append(path)
    return files


def test_no_serving_protocol_details_outside_the_predictions_package() -> None:
    """Model endpoint URLs and serving protocols stay inside this package."""
    offenders: list[str] = []
    for path in _application_files():
        text = path.read_text(encoding="utf-8")
        for pattern in FORBIDDEN_OUTSIDE_PREDICTIONS:
            if pattern in text:
                offenders.append(f"{path.relative_to(REPO_ROOT)} contains {pattern!r}")
    assert not offenders, (
        "serving-protocol details leaked outside packages/predictions: " + "; ".join(offenders)
    )


def test_fake_and_real_tools_satisfy_the_prediction_tools_protocol() -> None:
    """The shipped fake satisfies the same protocol as the real tools."""
    tools: PredictionTools = FakePredictionTools()
    assert isinstance(tools, PredictionTools)
    real = SimpleNamespace(
        predict_churn=predict_churn,
        predict_fraud=predict_fraud,
        predict_qoe=predict_qoe,
    )
    assert isinstance(real, PredictionTools)


@pytest.mark.parametrize(
    ("tool", "parameter_names", "return_type"),
    [
        (predict_churn, ["customer_ids"], list[ChurnPrediction]),
        (predict_fraud, ["transaction_ids"], list[FraudPrediction]),
        (predict_qoe, ["customer_ids"], list[QoePrediction]),
    ],
)
def test_frozen_tool_signatures(
    tool: Callable[..., object],
    parameter_names: list[str],
    return_type: object,
) -> None:
    """The signature matches contracts/prediction-tools-api.md §2."""
    parameters = inspect.signature(tool).parameters
    assert list(parameters) == parameter_names
    assert all(parameter.default is inspect.Parameter.empty for parameter in parameters.values())
    assert get_type_hints(tool)["return"] == return_type
