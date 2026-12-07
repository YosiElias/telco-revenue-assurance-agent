"""Shared library for the telco revenue assurance agent quickstart.

The public surface is documented in ``packages/common/API.md`` — the symbol
index every component consumes instead of reading this package's source. If a
symbol is not in API.md, it is private.
"""

from common.clock import Clock, SystemClock
from common.errors import (
    ErrorCode,
    ErrorDetail,
    ErrorEnvelope,
    InternalError,
    NotFoundError,
    QuickstartError,
    UpstreamDependency,
    UpstreamUnavailableError,
    ValidationError,
)
from common.http import create_async_client
from common.logging import (
    configure_logging,
    get_correlation_id,
    log_scope,
    new_correlation_id,
    set_correlation_id,
)
from common.models import BaseModel
from common.resilience import retry_with_backoff, wait_until
from common.settings import BaseAppSettings

__all__ = [
    "BaseAppSettings",
    "BaseModel",
    "Clock",
    "ErrorCode",
    "ErrorDetail",
    "ErrorEnvelope",
    "InternalError",
    "NotFoundError",
    "QuickstartError",
    "SystemClock",
    "UpstreamDependency",
    "UpstreamUnavailableError",
    "ValidationError",
    "configure_logging",
    "create_async_client",
    "get_correlation_id",
    "log_scope",
    "new_correlation_id",
    "retry_with_backoff",
    "set_correlation_id",
    "wait_until",
]
