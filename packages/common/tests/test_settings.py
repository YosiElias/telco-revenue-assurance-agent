"""Settings-base tests: env reading, extra-variable tolerance, startup failure."""

from __future__ import annotations

import pytest
from pydantic_settings import SettingsConfigDict

from common.settings import BaseAppSettings


class ToolSettings(BaseAppSettings):
    # Tests must not pick up a developer's local .env file.
    model_config = SettingsConfigDict(env_file=None)

    endpoint_url: str
    timeout_seconds: int = 30


class TestBaseAppSettings:
    def test_reads_values_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ENDPOINT_URL", "http://churn-lgbm-predictor:80")
        monkeypatch.setenv("TIMEOUT_SECONDS", "45")
        settings = ToolSettings()
        assert settings.endpoint_url == "http://churn-lgbm-predictor:80"
        assert settings.timeout_seconds == 45

    def test_defaults_apply_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ENDPOINT_URL", "http://x:80")
        monkeypatch.delenv("TIMEOUT_SECONDS", raising=False)
        settings = ToolSettings()
        assert settings.timeout_seconds == 30

    def test_unknown_environment_variables_are_ignored(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Kubernetes injects unrelated variables (service links, OGX_PORT tcp://
        # forms, KUBERNETES_*); a strict base would crash the process on them.
        monkeypatch.setenv("ENDPOINT_URL", "http://x:80")
        monkeypatch.setenv("OGX_PORT", "tcp://10.43.12.9:8321")
        monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.43.0.1")
        settings = ToolSettings()
        assert settings.endpoint_url == "http://x:80"

    def test_missing_required_variable_fails_naming_the_variable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The spec's rule: required vars fail at startup with an error naming
        # the variable, never at import and never as a None-URL failure later.
        monkeypatch.delenv("ENDPOINT_URL", raising=False)
        with pytest.raises(Exception) as excinfo:
            ToolSettings()
        assert "endpoint_url" in str(excinfo.value)
