"""Bounded schema-readiness wait for the seed Job.

The wait's predicate is schema readiness, not bare connectivity: the
Alembic version stamp must equal the expected head AND every store table
must be visible (``information_schema`` through the dialect inspector). A
database that accepts connections but has not finished migrating keeps the
wait polling — the generator would otherwise write into missing tables and
die in a confusing relational error.

The deadline is bounded: on timeout, ``wait_for_schema`` raises
``TimeoutError`` and the Job entrypoint exits non-zero (never an unbounded
``while True`` loop). The check itself is sync (one short connection per
poll); the async wrapper moves it off the event loop between polls.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from common.resilience import wait_until

#: The store tables that must exist before seeding.
REQUIRED_TABLES: tuple[str, ...] = ("customers", "transactions", "seed_marker")

#: Default bounds for the readiness wait (the Job's activeDeadlineSeconds is
#: the outer backstop, not the retry policy).
SCHEMA_WAIT_TIMEOUT_SECONDS = 120.0
SCHEMA_WAIT_POLL_SECONDS = 2.0


def check_schema_ready(
    engine: sa.Engine,
    *,
    expected_migration_version: str,
    required_tables: Sequence[str] = REQUIRED_TABLES,
) -> bool:
    """One-shot readiness check: version stamp matches, all tables visible.

    Any connection or introspection failure counts as not-ready (the poll
    retries); only a full match returns ``True``.
    """
    try:
        with engine.connect() as connection:
            inspector = sa.inspect(connection)
            if not inspector.has_table("alembic_version"):
                return False
            version = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar()
            if version != expected_migration_version:
                return False
            visible = set(inspector.get_table_names())
            return set(required_tables) <= visible
    except SQLAlchemyError:
        return False


async def wait_for_schema(
    engine: sa.Engine,
    *,
    timeout_seconds: float,
    expected_migration_version: str,
    poll_interval: float = SCHEMA_WAIT_POLL_SECONDS,
    required_tables: Sequence[str] = REQUIRED_TABLES,
) -> None:
    """Poll schema readiness until it holds or the deadline passes.

    Raises ``TimeoutError`` (carrying the description) at the deadline; the
    predicate is checked at least once.
    """

    async def predicate() -> bool:
        return await asyncio.to_thread(
            check_schema_ready,
            engine,
            expected_migration_version=expected_migration_version,
            required_tables=required_tables,
        )

    await wait_until(
        predicate,
        timeout_seconds=timeout_seconds,
        poll_interval=poll_interval,
        description="store schema readiness",
    )
