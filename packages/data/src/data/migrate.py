"""Migration entrypoint the chart's migration Job runs inside the api image.

``python -m data.migrate`` (exposed as ``make db-upgrade``): a bounded wait
for database readiness, then ``alembic upgrade head`` through this package's
chain. Exits non-zero on missing configuration, an unreachable database, or
a migration error — never hangs, never applies DDL at request time.

The one sanctioned sync surface in the package (see CONVENTIONS.md): Alembic
runs on the sync DSN while everything below the route layer stays async.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import ValidationError as PydanticValidationError

from common.logging import configure_logging
from common.resilience import wait_until
from data.config import DatabaseSettings
from data.database import DatabaseManager

WAIT_TIMEOUT_SECONDS = 60.0
EXIT_OK = 0
EXIT_DATABASE_UNAVAILABLE = 1
EXIT_MIGRATION_FAILED = 1
EXIT_CONFIG_ERROR = 2

logger = logging.getLogger(__name__)


def alembic_directory() -> Path:
    """Return the package's migration chain, at ``packages/data/alembic``.

    The workspace deploys members editable (``uv sync``), so the repo
    checkout — and with it the chain — is present in every image that
    installed this package; fail loudly if it is not.
    """
    directory = Path(__file__).resolve().parents[2] / "alembic"
    if not directory.is_dir():
        raise RuntimeError(f"alembic chain not found at {directory}")
    return directory


def build_alembic_config(sync_dsn: str) -> Config:
    """Build the programmatic Config: script location plus the sync DSN."""
    config = Config()
    config.set_main_option("script_location", str(alembic_directory()))
    config.set_main_option("sqlalchemy.url", sync_dsn)
    return config


async def _wait_for_database(
    manager: DatabaseManager,
    # The entrypoint's wait bound; see WAIT_TIMEOUT_SECONDS.
    timeout: float,  # noqa: ASYNC109
) -> None:
    """Poll for readiness, bounded; each probe is itself timeout-bounded."""

    async def reachable() -> bool:
        return await manager.health_check()

    await wait_until(
        reachable,
        timeout_seconds=timeout,
        description="database readiness",
    )


def main() -> int:
    """Run the bounded wait, then ``alembic upgrade head``; return the exit code."""
    configure_logging()
    try:
        settings = DatabaseSettings()
    except PydanticValidationError as exc:
        logger.error(
            "database configuration error (missing or invalid environment "
            "variables, expected POSTGRES_HOST/PORT/DB/USER/PASSWORD): %s",
            exc,
        )
        return EXIT_CONFIG_ERROR

    manager = DatabaseManager(settings)
    try:
        asyncio.run(_wait_for_database(manager, WAIT_TIMEOUT_SECONDS))
    except TimeoutError:
        logger.error(
            "database not reachable within %ss at %s:%s/%s",
            WAIT_TIMEOUT_SECONDS,
            settings.postgres_host,
            settings.postgres_port,
            settings.postgres_db,
        )
        return EXIT_DATABASE_UNAVAILABLE
    finally:
        asyncio.run(manager.dispose())

    try:
        command.upgrade(build_alembic_config(settings.sync_dsn), "head")
    except Exception:
        logger.exception("alembic upgrade head failed")
        return EXIT_MIGRATION_FAILED

    logger.info(
        "database schema migrated to head at %s:%s/%s",
        settings.postgres_host,
        settings.postgres_port,
        settings.postgres_db,
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
