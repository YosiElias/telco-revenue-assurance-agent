"""Base class for every pydantic-settings settings class in the workspace.

Rules this base encodes (from the implementation spec's conventions):

- **Never read ``os.environ`` directly** — all configuration arrives through a
  pydantic-settings class subclassing :class:`common.settings.BaseAppSettings`.
- **Unknown variables are ignored** (``extra="ignore"``): Kubernetes injects a
  stream of unrelated variables (``KUBERNETES_*``, ``OGX_PORT`` in ``tcp://``
  form, service links) and a strict base would crash on all of them.
- **Required variables fail at startup, never at import**: declare the field
  without a default and instantiate the settings class inside application
  startup (FastAPI lifespan, Job ``__main__``), never at module level.
  Pydantic's validation error then names the missing variable.

Usage::

    class DataServiceSettings(BaseAppSettings):
        postgres_host: str               # required: absent env var fails at startup
        db_pool_size: int = 8

    settings = DataServiceSettings()     # call this in startup code, not at import
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class BaseAppSettings(BaseSettings):
    """Common base for component settings; see module docstring."""

    model_config = SettingsConfigDict(
        extra="ignore",
        env_file=".env",
        env_file_encoding="utf-8",
    )
