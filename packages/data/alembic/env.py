"""Alembic environment: sync engine, single Base metadata, per-migration txns.

The sync engine comes from the ``sqlalchemy.url`` config option when a caller
set one (``data.migrate`` sets it from ``DatabaseSettings.sync_dsn``; tests
point it at a scratch sqlite database), else from the environment through
``DatabaseSettings`` — DSN assembly stays in ``data.config`` either way.
``target_metadata`` is the models' single shared ``Base``, so autogenerate
compares against the real metadata (a second Base would empty the diff).
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from data.config import DatabaseSettings
from data.models import Base

config = context.config

target_metadata = Base.metadata


def _url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url:
        return url
    return DatabaseSettings().sync_dsn


def run_migrations_offline() -> None:
    """Emit SQL to stdout without a live connection (``--sql`` mode)."""
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transaction_per_migration=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run the chain against a live database, one transaction per migration."""
    engine = create_engine(_url(), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                transaction_per_migration=True,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
