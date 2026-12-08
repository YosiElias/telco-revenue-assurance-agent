"""Job entrypoint (``python -m datagen``): wait -> generate -> load -> marker.

The bounded schema wait runs first (non-zero exit on timeout), then the three
HuggingFace datasets download under bounded retry, then the store generates
deterministically from the seeded RNG and loads idempotently through the
version + config-hash marker. Every failure path exits non-zero with a
structured log line — the Job never hangs, and Helm's ``backoffLimit`` is the
last resort rather than the retry policy.

Exit codes: 0 seeded (or skipped as a no-op), 1 runtime failure (schema
never ready, downloads exhausted, generation invalid, load failed), 2 missing
or invalid configuration (the error names the variable).

The engine, loaders and wait bounds are injectable so the full entrypoint
pipeline is testable offline against a sqlite store and stub dataset frames.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping

import pydantic
import sqlalchemy as sa

from common.errors import QuickstartError
from common.logging import configure_logging
from data import DatabaseSettings
from datagen.join import generate_store
from datagen.load import GENERATOR_VERSION, config_fingerprint, seed_store
from datagen.settings import DatagenSettings
from datagen.sources import DatasetLoader, fetch_source_frames
from datagen.wait import (
    SCHEMA_WAIT_POLL_SECONDS,
    SCHEMA_WAIT_TIMEOUT_SECONDS,
    wait_for_schema,
)

logger = logging.getLogger(__name__)


async def run(
    settings: DatagenSettings,
    db_settings: DatabaseSettings,
    *,
    engine: sa.Engine | None = None,
    loaders: Mapping[str, DatasetLoader] | None = None,
    schema_wait_timeout_seconds: float = SCHEMA_WAIT_TIMEOUT_SECONDS,
    schema_wait_poll_seconds: float = SCHEMA_WAIT_POLL_SECONDS,
) -> int:
    """Run the full seed pipeline; returns the process exit code."""
    owns_engine = engine is None
    resolved = engine if engine is not None else sa.create_engine(db_settings.sync_dsn)
    try:
        try:
            await wait_for_schema(
                resolved,
                timeout_seconds=schema_wait_timeout_seconds,
                poll_interval=schema_wait_poll_seconds,
                expected_migration_version=db_settings.expected_migration_version,
            )
        except TimeoutError:
            logger.error(
                "store schema not ready in time; exiting non-zero",
                extra={
                    "timeout_seconds": schema_wait_timeout_seconds,
                    "expected_migration_version": db_settings.expected_migration_version,
                },
            )
            return 1

        try:
            sources = await fetch_source_frames(settings, loaders=loaders)
            store = generate_store(sources, settings)
            outcome = seed_store(
                store,
                resolved,
                generator_version=GENERATOR_VERSION,
                config_hash=config_fingerprint(settings),
            )
        except QuickstartError as error:
            logger.error("seed failed: %s", error)
            return 1
        except Exception:
            # The Job boundary: exhausted retries and anything unexpected
            # become a structured log line and a non-zero exit, never a
            # traceback or a hang (Helm's backoffLimit is the last resort).
            logger.exception("unexpected seed failure")
            return 1

        logger.info(
            "seed %s",
            outcome,
            extra={
                "outcome": outcome,
                "outlier_region": store.outlier_region,
                "qoe_churn_coupling": settings.qoe_churn_coupling,
                "customers": len(store.customers),
                "transactions": len(store.transactions),
                "config_hash": config_fingerprint(settings),
            },
        )
        return 0
    finally:
        if owns_engine:
            resolved.dispose()


def main() -> None:
    """Console entrypoint: logging first, then settings, then the pipeline."""
    configure_logging("INFO")
    try:
        settings = DatagenSettings()
        db_settings = DatabaseSettings()
    except pydantic.ValidationError as error:
        logger.error("invalid or missing configuration: %s", error)
        raise SystemExit(2) from error
    exit_code = asyncio.run(run(settings, db_settings))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
