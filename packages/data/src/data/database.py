"""Engine, session factory, request dependency, and migration gating.

The engine and session factory live for the process lifetime and are owned
by :class:`DatabaseManager` — one per worker process, built from settings at
startup (lazily, never at import: importing the package with no environment
must not target a silent default DSN). Callers inject an engine to test
against another database; that is the package's test seam.

``get_db()`` is the FastAPI request-path dependency: it yields a session,
commits on clean exit and rolls back on error — request paths own the
transaction. Background work (the scoring worker) uses ``manager.session()``
directly instead.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import sqlalchemy as sa
import sqlalchemy.exc
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from common.errors import InternalError, UpstreamDependency, UpstreamUnavailableError
from common.resilience import wait_until
from data.config import DatabaseSettings

DEFAULT_STATEMENT_TIMEOUT_MS = 60_000

_manager: DatabaseManager | None = None


async def select_one_probe(engine: AsyncEngine, timeout_seconds: float) -> bool:
    """Bounded ``SELECT 1`` via ``engine.begin()``.

    Returns False — never hangs, never raises — when the database is
    unreachable or the probe exceeds ``timeout_seconds``.
    """
    try:
        async with asyncio.timeout(timeout_seconds):
            async with engine.begin() as connection:
                await connection.execute(sa.text("SELECT 1"))
        return True
    except (TimeoutError, sa.exc.SQLAlchemyError, OSError):
        return False


class DatabaseManager:
    """Owns the process engine and session factory."""

    def __init__(
        self,
        settings: DatabaseSettings | None = None,
        *,
        engine: AsyncEngine | None = None,
    ) -> None:
        """Own the process engine and session factory.

        Inject ``engine`` (the test seam) or let the manager build one from
        ``settings`` (or the environment) with the pool knobs applied.
        """
        self._settings = settings
        if engine is not None:
            self._engine = engine
        else:
            effective = settings if settings is not None else DatabaseSettings()
            self._settings = effective
            timeout_seconds = max(1.0, effective.db_statement_timeout / 1000.0)
            self._engine = create_async_engine(
                effective.async_dsn,
                pool_pre_ping=True,
                pool_size=effective.db_pool_size,
                max_overflow=effective.db_max_overflow,
                pool_timeout=timeout_seconds,
                connect_args={
                    "timeout": timeout_seconds,
                    "server_settings": {"statement_timeout": str(effective.db_statement_timeout)},
                },
            )
        # expire_on_commit=False keeps materialized records readable after the
        # caller commits; SQLAlchemy 2's default eager-defaults mode ("auto")
        # fetches server defaults (created_at, uuid ids) with the INSERT via
        # RETURNING — under async SQLAlchemy an attribute still pending
        # postfetch would raise MissingGreenlet instead of loading lazily.
        self._sessionmaker = async_sessionmaker(
            self._engine, expire_on_commit=False, autoflush=False
        )

    @property
    def engine(self) -> AsyncEngine:
        """The process engine (the service layer's health-check target)."""
        return self._engine

    @property
    def settings(self) -> DatabaseSettings | None:
        """The settings the engine was built from (None for injected engines)."""
        return self._settings

    def session(self) -> AsyncSession:
        """Open a session context: ``async with manager.session()``.

        The worker mode (scoring runs, jobs); request paths use ``get_db``.
        """
        return self._sessionmaker()

    async def health_check(self) -> bool:
        """Probe with a bounded SELECT 1 (the statement timeout bounds it)."""
        timeout_ms = (
            self._settings.db_statement_timeout
            if self._settings is not None
            else DEFAULT_STATEMENT_TIMEOUT_MS
        )
        return await select_one_probe(self._engine, timeout_ms / 1000.0)

    async def wait_for_migration(
        self,
        expected_version: str,
        # The timeout parameter is contract-frozen (contracts/data-api.md §1).
        timeout: float,  # noqa: ASYNC109
    ) -> None:
        """Gate until the Alembic chain's head equals ``expected_version``.

        Raises :class:`~common.errors.UpstreamUnavailableError` (dependency
        ``database``) when the version never appears within ``timeout``
        seconds, and :class:`~common.errors.InternalError` naming both
        versions when the database is at a different head — a deployment
        mismatch, not a transient outage.
        """
        last_seen: str | None = None

        async def migrated() -> bool:
            nonlocal last_seen
            try:
                async with self._engine.connect() as connection:
                    result = await connection.execute(
                        sa.text("SELECT version_num FROM alembic_version")
                    )
                    row = result.fetchone()
            except (sa.exc.OperationalError, sa.exc.ProgrammingError):
                # No alembic_version table yet (or no database): not ready.
                last_seen = None
                return False
            last_seen = row[0] if row is not None else None
            return last_seen == expected_version

        try:
            await wait_until(
                migrated,
                timeout_seconds=timeout,
                description=f"database schema at version {expected_version!r}",
            )
        except TimeoutError:
            if last_seen is not None:
                raise InternalError(
                    f"database schema version is {last_seen!r}, expected {expected_version!r}"
                ) from None
            raise UpstreamUnavailableError(
                UpstreamDependency.DATABASE,
                f"schema version {expected_version!r} not ready within {timeout}s",
            ) from None

    async def dispose(self) -> None:
        """Release the engine's connections (process shutdown, tests)."""
        await self._engine.dispose()


def get_database_manager() -> DatabaseManager:
    """Return the process-wide manager, built from the environment.

    Construction happens at startup time (first request, lifespan, Job
    ``__main__``) — never at import — so missing environment variables fail
    loudly with an error naming the variable instead of silently targeting a
    default DSN.
    """
    global _manager  # noqa: PLW0603 — the lazy process singleton
    if _manager is None:
        _manager = DatabaseManager()
    return _manager


def set_database_manager(manager: DatabaseManager | None) -> None:
    """Replace or clear the process manager (app lifespan, tests)."""
    global _manager  # noqa: PLW0603 — the lazy process singleton
    _manager = manager


async def get_db() -> AsyncIterator[AsyncSession]:
    """Yield a session for a request; the request path owns the transaction.

    Driven as FastAPI drives dependencies-with-yield: commit on clean exit,
    rollback on error.
    """
    manager = get_database_manager()
    async with manager.session() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        if session.in_transaction():
            await session.commit()
