"""Application state and request-scoped dependencies.

``create_app`` builds one :class:`AppState` and hangs it on ``app.state``;
routes reach it through :func:`get_state`. The data-service factory is the
package's single seam to ``packages/data``: the real app wires an
engine-backed provider (one session per unit of work, committing on clean
exit like ``data.get_db``), while tests and the fake app yield the shipped
in-memory fake.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import cast

from fastapi import Request

from api.agent.llm_client import LLMBackend, OGXHealthProbe
from api.agent.tools import DataServiceFactory, ToolRegistry
from api.config import ApiSettings
from api.scoring.runner import ScoringQueue
from common.clock import Clock
from data import DatabaseManager, DataService, SqlAlchemyDataService, get_database_manager

#: Bound for one dependency health check in the readiness route.
HEALTH_CHECK_TIMEOUT_SECONDS = 5.0


@dataclass
class AppState:
    """The per-app wiring every route executes against."""

    settings: ApiSettings
    llm: LLMBackend
    tools: ToolRegistry
    scoring: ScoringQueue
    ogx_probe: OGXHealthProbe
    service_factory: DataServiceFactory
    clock: Clock
    health_check_timeout_seconds: float = HEALTH_CHECK_TIMEOUT_SECONDS
    #: Real-mode flags: which lifespan-managed services this app instance owns.
    owns_data_engine: bool = False
    owns_prediction_clients: bool = False


def get_state(request: Request) -> AppState:
    """Return the app's state (set by ``create_app``)."""
    return cast(AppState, request.app.state.api_state)


async def get_data_service(request: Request) -> AsyncIterator[DataService]:
    """Request-scoped data service; the provider commits on clean exit."""
    state = get_state(request)
    async with state.service_factory() as service:
        yield service


def build_real_service_factory() -> DataServiceFactory:
    """Build the engine-backed provider: one session per unit of work, committing.

    Mirrors ``data.get_db`` semantics for non-request callers (the scoring
    worker, the health route, the trigger route's create-then-enqueue unit of
    work): the caller owns the transaction, so the context manager commits on
    clean exit and rolls back on error.
    """
    manager: DatabaseManager = get_database_manager()

    @asynccontextmanager
    async def provide() -> AsyncIterator[DataService]:
        async with manager.session() as session:
            service = SqlAlchemyDataService(session, engine=manager.engine)
            try:
                yield service
                await session.commit()
            except BaseException:
                await session.rollback()
                raise

    return provide


def fake_service_factory(service: DataService) -> DataServiceFactory:
    """Build a provider always yielding one long-lived service (tests, fake)."""

    @asynccontextmanager
    async def provide() -> AsyncIterator[DataService]:
        yield service

    return provide
