"""The readiness route: bounded database and OGX checks (``api-http``)."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Request

from api import openapi_texts
from api.schemas import Error, HealthCheck, HealthStatus
from api.state import AppState, get_state
from common.errors import UpstreamDependency, UpstreamUnavailableError

router = APIRouter()

_LOGGER = logging.getLogger(__name__)


@router.get(
    "/api/v1/health",
    openapi_extra={"description": openapi_texts.GET_HEALTH_DESCRIPTION},
    responses={
        "200": {
            "description": openapi_texts.GET_HEALTH_200_DESCRIPTION,
            "content": {"application/json": {"example": openapi_texts.GET_HEALTH_200_EXAMPLE}},
        },
        "503": {
            "model": Error,
            "description": openapi_texts.GET_HEALTH_503_DESCRIPTION,
            "content": {"application/json": {"example": openapi_texts.GET_HEALTH_503_EXAMPLE}},
        },
        "500": {
            "model": Error,
            "description": openapi_texts.GET_HEALTH_500_DESCRIPTION,
            "content": {"application/json": {"example": openapi_texts.INTERNAL_ERROR_EXAMPLE}},
        },
    },
)
async def get_health(request: Request) -> HealthStatus:
    """Readiness probe (bounded; never hangs on a dead dependency)."""
    state = get_state(request)
    database_ok, ogx_ok = await asyncio.gather(
        _database_ok(state), state.ogx_probe.check(), return_exceptions=False
    )
    if database_ok and ogx_ok:
        return HealthStatus(
            status="ok",
            checks=[
                HealthCheck(name="database", status="ok"),
                HealthCheck(name="ogx", status="ok"),
            ],
        )
    failing = UpstreamDependency.DATABASE if not database_ok else UpstreamDependency.OGX
    _LOGGER.warning(
        "readiness check failed",
        extra={"database_ok": database_ok, "ogx_ok": ogx_ok},
    )
    raise UpstreamUnavailableError(failing, "One or more dependency checks failed")


async def _database_ok(state: AppState) -> bool:
    """Run the bounded database health check (never hangs)."""
    try:
        async with state.service_factory() as service:
            return await asyncio.wait_for(
                service.health_check(), timeout=state.health_check_timeout_seconds
            )
    except TimeoutError:
        _LOGGER.warning("database health check timed out")
        return False
    except Exception:
        # The data layer maps database failures to typed errors; anything
        # raised here still means "not healthy", never a hang.
        _LOGGER.warning("database health check failed", exc_info=True)
        return False
