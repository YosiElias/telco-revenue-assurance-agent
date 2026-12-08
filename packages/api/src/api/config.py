"""Settings for the backend API package.

Every configurable value is an environment variable declared in the backend
work unit's ``env_vars`` (rendered from Helm values). ``ApiSettings`` is
instantiated inside :func:`api.main.create_app` — startup code, never import
time — so a missing required variable fails there with an error naming the
variable. Internal tuning values that are not deployment configuration (the
health-probe bound, the result-store TTL, the history window, the worker poll
interval) are module constants elsewhere, not settings.
"""

from __future__ import annotations

from pydantic import Field, field_validator

from common.settings import BaseAppSettings

#: The pinned model-id candidates from ``contracts/ogx-agent-api.md`` §2.
#: ``AGENT_MODEL_ID`` prefixes this order (the configured id is tried first,
#: then the remaining pinned candidates); its default is candidate 1.
PINNED_MODEL_CANDIDATES: tuple[str, ...] = (
    "llama-3-1-8b-instruct/meta-llama/Llama-3.1-8B-Instruct",
    "llama-3-1-8b-instruct",
    "meta-llama/Llama-3.1-8B-Instruct",
)


def normalize_ogx_base_url(base_url: str) -> str:
    """Normalize an OGX base URL to always end at ``/v1`` (no chat/completions).

    Accepts ``...:8321``, ``...:8321/v1`` and ``...:8321/v1/chat/completions``
    (with or without trailing slashes) per ``contracts/ogx-agent-api.md`` §1.
    Only http(s) URLs are valid — the Kubernetes-injected ``OGX_PORT``
    (``tcp://host:port``) form is rejected, never parsed.
    """
    stripped = base_url.strip()
    if not stripped.startswith(("http://", "https://")):
        message = "OGX_BASE_URL must be an http(s) URL (never tcp://), got {value!r}"
        raise ValueError(message)
    normalized = stripped.rstrip("/")
    if normalized.endswith("/chat/completions"):
        normalized = normalized[: -len("/chat/completions")]
    if normalized.endswith("/v1"):
        return normalized
    return f"{normalized}/v1"


class ApiSettings(BaseAppSettings):
    """Backend environment settings (the backend work unit's ``env_vars``)."""

    # Required: OGX base URL, accepted as ...:8321, ...:8321/v1 or
    # ...:8321/v1/chat/completions and normalized to end at /v1. The
    # Kubernetes-injected OGX_PORT (tcp:// form) is never read.
    ogx_base_url: str
    # Required: bearer token for OGX (placeholder "fake" in-cluster).
    ogx_api_key: str
    # Candidate 1 of the model-id fallback order (contracts/ogx-agent-api.md).
    agent_model_id: str = "llama-3-1-8b-instruct/meta-llama/Llama-3.1-8B-Instruct"
    llm_timeout_seconds: float = Field(default=180.0, gt=0.0)
    agent_max_iterations: int = Field(default=20, ge=1)
    scoring_batch_size: int = Field(default=500, ge=1)
    tool_result_max_rows: int = Field(default=5000, ge=1)
    tool_result_max_chars: int = Field(default=8000, ge=1)
    agent_turn_deadline_seconds: float = Field(default=280.0, gt=0.0)

    @field_validator("ogx_base_url")
    @classmethod
    def _normalize_base_url(cls, value: str) -> str:
        """Store the normalized /v1 form; fail startup on non-http(s) values."""
        return normalize_ogx_base_url(value)

    @property
    def model_candidates(self) -> tuple[str, ...]:
        """The configured model id first, then the remaining pinned candidates."""
        configured = self.agent_model_id
        rest = (candidate for candidate in PINNED_MODEL_CANDIDATES if candidate != configured)
        return (configured, *rest)
