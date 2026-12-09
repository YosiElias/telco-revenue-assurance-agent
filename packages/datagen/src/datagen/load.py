"""Idempotent bulk load of the generated store: marker, reload, COPY path.

Seed-state idempotency is keyed on a marker row — generator version plus a
hash of the generation-relevant configuration — in the ``seed_marker`` table
owned by the data package's models (the table the migration creates). The
semantics, extended from the pinned seed-Job approach:

* a marker that matches exactly makes the seed a no-op (exit path returns
  "skipped") — never a row-count probe, which cannot detect a changed
  generator or configuration;
* an absent or mismatched marker reloads: both store tables are emptied and
  reloaded, and the marker is updated, all inside ONE transaction — a failure
  at any point rolls back and leaves the previously seeded store untouched
  (hook re-runs can therefore never duplicate rows or leave a half-seeded
  store).

Bulk loading never goes through per-row ORM adds. On PostgreSQL the rows go
through COPY FROM STDIN (CSV format, spooled to memory with a disk overflow
so ~1.2M rows never sit in one string); on every other dialect (the sqlite
test path) the rows go through chunked Core ``executemany`` inserts. Both
paths run inside the single reload transaction.
"""

from __future__ import annotations

import csv
import hashlib
import json
import tempfile
from typing import IO, Protocol, cast

import numpy as np
import pandas as pd
import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from common.errors import UpstreamDependency, UpstreamUnavailableError
from data.models import Customer, SeedMarker, Transaction
from datagen.join import GeneratedStore
from datagen.settings import DatagenSettings

#: The store tables, typed (the ORM classes' ``__table__`` attribute is
#: declared as its base type in SQLAlchemy's own annotations).
CUSTOMERS_TABLE = cast(sa.Table, Customer.__table__)
TRANSACTIONS_TABLE = cast(sa.Table, Transaction.__table__)
SEED_MARKER_TABLE = cast(sa.Table, SeedMarker.__table__)

#: Bumped whenever generated output can change shape or semantics for the
#: same configuration; part of the seed marker. Version 2 carries the churn
#: model's full 14-feature set on customers (revision 002 of the schema).
GENERATOR_VERSION = "2"

#: Chunk size for the chunked-insert path (rows per executemany statement).
INSERT_CHUNK_ROWS = 5_000

#: In-memory spool ceiling for the COPY path before spilling to disk.
COPY_SPOOL_MAX_BYTES = 64 * 1024 * 1024

#: The store tables the reload empties, in deletion order.
RELOAD_TABLES: tuple[sa.Table, ...] = (
    TRANSACTIONS_TABLE,
    CUSTOMERS_TABLE,
)


def config_fingerprint(settings: DatagenSettings) -> str:
    """SHA-256 over the canonical JSON of the generation-relevant settings.

    Together with ``GENERATOR_VERSION`` this keys the skip/reload decision:
    any configuration change that can alter generated rows produces a new
    fingerprint and therefore a replacement reload.
    """
    payload = json.dumps(settings.generation_config(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def read_marker(engine: sa.Engine) -> tuple[str, str] | None:
    """Return the stored ``(generator_version, config_hash)``, or ``None`` when absent."""
    with engine.connect() as connection:
        return _read_marker(connection)


def _read_marker(connection: sa.Connection) -> tuple[str, str] | None:
    row = connection.execute(
        sa.select(SEED_MARKER_TABLE.c.generator_version, SEED_MARKER_TABLE.c.config_hash).where(
            SEED_MARKER_TABLE.c.id == 1
        )
    ).first()
    if row is None:
        return None
    return str(row[0]), str(row[1])


def seed_store(
    store: GeneratedStore,
    engine: sa.Engine,
    *,
    generator_version: str = GENERATOR_VERSION,
    config_hash: str,
    chunk_rows: int = INSERT_CHUNK_ROWS,
) -> str:
    """Load the store idempotently; returns ``"skipped"`` or ``"reloaded"``.

    A matching marker (same generator version and config hash) is a no-op.
    Anything else reloads both tables and updates the marker inside one
    transaction. Database failures raise ``UpstreamUnavailableError``
    (dependency ``database``) after the transaction has rolled back.
    """
    try:
        with engine.begin() as connection:
            if _read_marker(connection) == (generator_version, config_hash):
                return "skipped"
            for table in RELOAD_TABLES:
                connection.execute(table.delete())
            _bulk_insert(
                connection,
                TRANSACTIONS_TABLE,
                store.transactions,
                chunk_rows=chunk_rows,
            )
            _bulk_insert(
                connection,
                CUSTOMERS_TABLE,
                store.customers,
                chunk_rows=chunk_rows,
            )
            connection.execute(SEED_MARKER_TABLE.delete())
            connection.execute(
                sa.insert(SEED_MARKER_TABLE),
                [
                    {
                        "id": 1,
                        "generator_version": generator_version,
                        "config_hash": config_hash,
                    }
                ],
            )
    except SQLAlchemyError as error:
        message = f"seed reload failed and rolled back: {error}"
        raise UpstreamUnavailableError(UpstreamDependency.DATABASE, message) from error
    return "reloaded"


def _plain(value: object) -> object:
    """Normalize a numpy scalar to its plain Python equivalent for the driver."""
    if isinstance(value, np.generic):
        return value.item()
    return value


def _chunk_records(
    frame: pd.DataFrame, columns: list[str], start: int, stop: int
) -> list[dict[str, object]]:
    """Build one chunk of insert rows, table-column-ordered, plain Python values."""
    chunk = frame.iloc[start:stop][columns]
    return [
        {name: _plain(value) for name, value in zip(columns, row, strict=True)}
        for row in chunk.itertuples(index=False, name=None)
    ]


def _insert_columns(table: sa.Table, frame: pd.DataFrame) -> list[str]:
    """Table columns present in the frame, in table order.

    The ``id`` identity primary keys are deliberately absent from generated
    frames — the database generates them — and any column the server defaults
    (the marker's ``seeded_at``) is only inserted when the frame carries it.
    """
    return [column.name for column in table.columns if column.name in frame.columns]


def _bulk_insert(
    connection: sa.Connection,
    table: sa.Table,
    frame: pd.DataFrame,
    *,
    chunk_rows: int,
) -> None:
    """Bulk-load one table: COPY on PostgreSQL, chunked executemany otherwise."""
    if connection.dialect.name == "postgresql":
        _copy_insert(connection, table, frame)
        return
    columns = _insert_columns(table, frame)
    for start in range(0, len(frame), chunk_rows):
        records = _chunk_records(frame, columns, start, start + chunk_rows)
        connection.execute(sa.insert(table), records)


class _CopyCursor(Protocol):
    """The psycopg2-specific cursor surface the COPY path uses."""

    def copy_expert(self, sql: str, file: IO[str]) -> None: ...


def _copy_field(value: object) -> object:
    """Serialize one value for COPY's CSV format (None becomes NULL)."""
    if value is None:
        return ""
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _copy_statement(table: sa.Table, columns: list[str]) -> str:
    """Build the COPY statement for one table, mixed-case column names quoted."""
    quoted = ", ".join(f'"{name}"' for name in columns)
    return f"COPY {table.name} ({quoted}) FROM STDIN WITH (FORMAT csv)"


def _copy_insert(connection: sa.Connection, table: sa.Table, frame: pd.DataFrame) -> None:
    """Stream the frame into PostgreSQL through COPY FROM STDIN.

    The CSV is spooled in memory with a disk overflow, so the full table is
    never held as one string. ``csv`` quoting handles embedded separators;
    ``None`` serializes as an unquoted empty field, which COPY's CSV mode
    reads as NULL.
    """
    columns = _insert_columns(table, frame)
    ordered = frame[columns]
    with tempfile.SpooledTemporaryFile(
        mode="w+", encoding="utf-8", max_size=COPY_SPOOL_MAX_BYTES
    ) as spool:
        writer = csv.writer(spool, lineterminator="\n")
        for row in ordered.itertuples(index=False, name=None):
            writer.writerow([_copy_field(value) for value in row])
        spool.seek(0)
        cursor = cast(_CopyCursor, connection.connection.cursor())
        cursor.copy_expert(_copy_statement(table, columns), spool)
