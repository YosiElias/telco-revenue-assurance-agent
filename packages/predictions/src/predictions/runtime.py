"""Runtime state for the prediction tools.

``start_prediction_clients`` (called by the backend lifespan, ordered after
the data engine starts) validates ``PredictionSettings``, builds one shared
httpx client per model backend, and wires the process-lifetime prediction
cache; ``stop_prediction_clients`` closes the clients and resets the
installed state on shutdown (before the data engine stops). The tools
resolve this state per call — calling one before startup raises
``RuntimeError``.

Feature data is fetched through the ``DataService`` protocol: by default one
session per fetch from the process-wide data manager, replaceable via
``set_prediction_data_service`` — how tests install the shipped in-memory
fake. The cache lives for the process lifetime: it survives a client
restart, and ``MODEL_SERVING_VERSION`` is part of every key so a bump (a
retrain) invalidates prior entries.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass

import httpx

from common.clock import SystemClock
from common.errors import InternalError
from data import DataService, SqlAlchemyDataService, get_database_manager
from predictions import http
from predictions.cache import PredictionCache, PredictionResult
from predictions.settings import PredictionSettings

#: A provider of one ``DataService`` per fetch (tests yield the shipped fake).
DataServiceFactory = Callable[[], AbstractAsyncContextManager[DataService]]


@dataclass
class ModelClients:
    """One shared client per model backend, per the lifecycle contract."""

    churn: httpx.AsyncClient
    fraud: httpx.AsyncClient
    qoe: httpx.AsyncClient


class PredictionRuntime:
    """The per-start state the tool functions execute against."""

    def __init__(
        self,
        *,
        settings: PredictionSettings,
        clients: ModelClients,
        cache: PredictionCache,
    ) -> None:
        """Capture validated settings, the shared clients, and the cache."""
        self.settings = settings
        self.clients = clients
        self.cache = cache

    async def aclose(self) -> None:
        """Close every model-backend client (lifespan shutdown)."""
        for client in (self.clients.churn, self.clients.fraud, self.clients.qoe):
            await client.aclose()


_RUNTIME: PredictionRuntime | None = None
_CACHE: PredictionCache | None = None
_DATA_SERVICE_FACTORY: DataServiceFactory | None = None


def current_runtime() -> PredictionRuntime:
    """Return the started runtime; RuntimeError before ``start_prediction_clients``."""
    if _RUNTIME is None:
        raise RuntimeError(
            "prediction clients are not started; call start_prediction_clients() first"
        )
    return _RUNTIME


def set_prediction_data_service(factory: DataServiceFactory) -> None:
    """Install the data-service provider the tools fetch features through.

    The default (used while unset) opens one session per fetch from the
    process-wide data manager, so the backend lifespan only has to order the
    data engine start before ``start_prediction_clients``. Tests install a
    context manager yielding the shipped in-memory fake. Cleared by
    ``stop_prediction_clients``.
    """
    global _DATA_SERVICE_FACTORY  # noqa: PLW0603 — the installed test/custom seam
    _DATA_SERVICE_FACTORY = factory


@asynccontextmanager
async def _process_manager_data_service() -> AsyncIterator[DataService]:
    manager = get_database_manager()
    async with manager.session() as session:
        yield SqlAlchemyDataService(session)


async def fetch_via_data_service[T](fetch: Callable[[DataService], Awaitable[T]]) -> T:
    """Run one read-only fetch inside a data-service context."""
    factory = (
        _DATA_SERVICE_FACTORY
        if _DATA_SERVICE_FACTORY is not None
        else _process_manager_data_service
    )
    async with factory() as service:
        return await fetch(service)


def plan_unique_inputs[T](inputs: list[T]) -> tuple[list[T], dict[T, list[int]]]:
    """Deduplicated inputs (input order) and the positions each occupies."""
    positions: dict[T, list[int]] = {}
    for position, item in enumerate(inputs):
        positions.setdefault(item, []).append(position)
    return list(positions), positions


def finalize_slots[T](slots: list[T | None]) -> list[T]:
    """Convert filled slots to results; InternalError on an unfilled slot."""
    finalized: list[T] = []
    for position, slot in enumerate(slots):
        if slot is None:
            raise InternalError(f"prediction slot {position} was not filled")
        finalized.append(slot)
    return finalized


def fill_slots[T, R](
    slots: list[R | None], positions: dict[T, list[int]], item: T, value: R
) -> None:
    """Write one result into every position the item occupies."""
    for position in positions[item]:
        slots[position] = value


def serve_cached[T: (str, int), R: PredictionResult](
    cache: PredictionCache,
    *,
    tool_name: str,
    version: str,
    unique_ids: list[T],
    positions: dict[T, list[int]],
    slots: list[R | None],
    result_type: type[R],
) -> list[T]:
    """Fill slots from cache hits; return the miss ids in input order."""
    misses: list[T] = []
    for item in unique_ids:
        cached = cache.get_as(tool_name, item, version, result_type)
        if cached is not None:
            fill_slots(slots, positions, item, cached)
        else:
            misses.append(item)
    return misses


async def start_prediction_clients() -> None:
    """Validate settings and start one shared client per model backend.

    Raises pydantic's ``ValidationError`` naming any missing variable —
    never a ``None``-URL failure at first prediction. The cache is created
    once per process and reused across restarts; its bounds are fixed at
    first start.
    """
    global _CACHE, _RUNTIME  # noqa: PLW0603 — module-level lifecycle state
    if _RUNTIME is not None:
        raise RuntimeError("prediction clients already started")
    settings = PredictionSettings()
    clients = ModelClients(
        churn=http.create_model_client(settings.prediction_timeout_seconds),
        fraud=http.create_model_client(settings.prediction_timeout_seconds),
        qoe=http.create_model_client(settings.prediction_timeout_seconds),
    )
    if _CACHE is None:
        _CACHE = PredictionCache(
            ttl_seconds=settings.prediction_cache_ttl_seconds,
            max_entries=settings.prediction_cache_max_entries,
            clock=SystemClock(),
        )
    _RUNTIME = PredictionRuntime(settings=settings, clients=clients, cache=_CACHE)


async def stop_prediction_clients() -> None:
    """Stop the clients and reset installed state (cached entries stay)."""
    global _DATA_SERVICE_FACTORY, _RUNTIME  # noqa: PLW0603 — lifecycle state
    runtime = _RUNTIME
    _RUNTIME = None
    _DATA_SERVICE_FACTORY = None
    if runtime is not None:
        await runtime.aclose()
