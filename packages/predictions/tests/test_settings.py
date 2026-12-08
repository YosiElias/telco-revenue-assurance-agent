"""PredictionSettings: startup validation, never import-time env reads.

Import succeeds with every endpoint variable unset; validation raises at
startup with an error naming the missing variable — never a ``None``-URL
failure at the first prediction. Tools called before
``start_prediction_clients`` raise ``RuntimeError``.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from _fixtures import TEST_ENV
from pydantic import ValidationError as PydanticValidationError

from predictions import PredictionSettings, predict_churn, start_prediction_clients

ENDPOINT_VARIABLES = ("CHURN_INFERENCE_URL", "FRAUD_INFERENCE_URL", "QOE_INFERENCE_URL")


def test_import_succeeds_without_endpoint_variables() -> None:
    """Importing the package never reads endpoint variables."""
    env = {name: value for name, value in os.environ.items() if name not in ENDPOINT_VARIABLES}
    result = subprocess.run(
        [sys.executable, "-c", "import predictions"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_missing_endpoint_variable_raises_validation_error_naming_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each missing variable is named in the validation error."""
    for name in ENDPOINT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(PydanticValidationError) as excinfo:
        PredictionSettings()
    message = str(excinfo.value)
    assert "churn_inference_url" in message
    assert "fraud_inference_url" in message
    assert "qoe_inference_url" in message


async def test_start_prediction_clients_validates_settings_at_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Startup (not import, not first prediction) is where validation fires."""
    for name in ENDPOINT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(PydanticValidationError) as excinfo:
        await start_prediction_clients()
    assert "churn_inference_url" in str(excinfo.value)
    with pytest.raises(RuntimeError, match="start_prediction_clients"):
        await predict_churn(["C-1"])


async def test_calling_a_tool_before_start_raises_runtime_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tool call before start fails as RuntimeError, not a None URL."""
    for name, value in TEST_ENV.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match="start_prediction_clients"):
        await predict_churn(["C-1"])


def test_defaults_match_the_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """Timeout, TTL, bound, and version defaults come from the contract."""
    for name, value in TEST_ENV.items():
        monkeypatch.setenv(name, value)
    settings = PredictionSettings()
    assert settings.prediction_timeout_seconds == 30.0
    assert settings.prediction_cache_ttl_seconds == 3600.0
    assert settings.prediction_cache_max_entries == 10000
    assert settings.model_serving_version == "1"


def test_overrides_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every knob is an environment variable."""
    for name, value in TEST_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PREDICTION_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("PREDICTION_CACHE_TTL_SECONDS", "5")
    monkeypatch.setenv("PREDICTION_CACHE_MAX_ENTRIES", "3")
    monkeypatch.setenv("MODEL_SERVING_VERSION", "42")
    settings = PredictionSettings()
    assert settings.prediction_timeout_seconds == 12.5
    assert settings.prediction_cache_ttl_seconds == 5.0
    assert settings.prediction_cache_max_entries == 3
    assert settings.model_serving_version == "42"


def test_out_of_range_values_fail_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Timeout and cache bounds are validated at startup."""
    for name, value in TEST_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PREDICTION_TIMEOUT_SECONDS", "0")
    with pytest.raises(PydanticValidationError):
        PredictionSettings()
    monkeypatch.setenv("PREDICTION_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("PREDICTION_CACHE_MAX_ENTRIES", "0")
    with pytest.raises(PydanticValidationError):
        PredictionSettings()
