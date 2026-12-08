"""Load: marker idempotency, replace-not-append, single-transaction reload,
and the bulk-load path (datagen-ac-7, ac-9).
"""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path
from typing import cast

import pytest
import sqlalchemy as sa
from _sources import (
    default_sources,
    make_settings,
    store_aggregates,
    store_engine,
    table_counts,
)

from common.errors import UpstreamUnavailableError
from datagen import GeneratedStore, config_fingerprint, generate_store, seed_store
from datagen.load import (
    CUSTOMERS_TABLE,
    GENERATOR_VERSION,
    INSERT_CHUNK_ROWS,
    SEED_MARKER_TABLE,
    TRANSACTIONS_TABLE,
    _bulk_insert,
    _copy_field,
    _copy_statement,
    _insert_columns,
)
from datagen.settings import DatagenSettings


def _broken_store(seed: int) -> GeneratedStore:
    """A valid store with one transaction row violating the Fraud CHECK."""
    store = generate_store(default_sources(), make_settings(datagen_seed=seed))
    fraud = store.transactions["Fraud"].to_numpy().copy()
    fraud[3] = 9
    transactions = store.transactions.assign(Fraud=fraud)
    return GeneratedStore(
        customers=store.customers,
        transactions=transactions,
        outlier_region=store.outlier_region,
    )


def test_marker_written_with_version_and_config_hash(tmp_path: Path) -> None:
    engine = store_engine(tmp_path / "store.db")
    settings = make_settings()
    store = generate_store(default_sources(), settings)
    assert seed_store(store, engine, config_hash=config_fingerprint(settings)) == "reloaded"
    with engine.connect() as connection:
        rows = connection.execute(sa.select(SEED_MARKER_TABLE)).all()
    assert len(rows) == 1
    assert rows[0].id == 1
    assert rows[0].generator_version == GENERATOR_VERSION
    assert rows[0].config_hash == config_fingerprint(settings)
    engine.dispose()


def test_matching_marker_is_a_no_op(tmp_path: Path) -> None:
    engine = store_engine(tmp_path / "store.db")
    settings = make_settings()
    store = generate_store(default_sources(), settings)
    assert seed_store(store, engine, config_hash=config_fingerprint(settings)) == "reloaded"
    first_counts = table_counts(engine)
    first_aggregates = store_aggregates(engine)
    assert seed_store(store, engine, config_hash=config_fingerprint(settings)) == "skipped"
    assert table_counts(engine) == first_counts
    assert store_aggregates(engine) == first_aggregates
    engine.dispose()


def test_changed_config_hash_replaces_not_appends(tmp_path: Path) -> None:
    engine = store_engine(tmp_path / "store.db")
    first_settings = make_settings(datagen_seed=11)
    second_settings = make_settings(datagen_seed=99)
    first = generate_store(default_sources(), first_settings)
    second = generate_store(default_sources(), second_settings)
    assert config_fingerprint(first_settings) != config_fingerprint(second_settings)

    assert seed_store(first, engine, config_hash=config_fingerprint(first_settings)) == "reloaded"
    assert seed_store(second, engine, config_hash=config_fingerprint(second_settings)) == "reloaded"

    counts = table_counts(engine)
    assert counts["customers"] == len(second.customers)
    assert counts["transactions"] == len(second.transactions)
    # The replacement data really is the second store's, not a blend.
    with engine.connect() as connection:
        total_bills = float(
            connection.execute(sa.text('SELECT SUM("TotalBillAmount") FROM customers')).scalar_one()
        )
    assert total_bills == pytest.approx(float(second.customers["TotalBillAmount"].sum()))
    engine.dispose()


def test_reseed_same_config_reproduces_identical_aggregates(tmp_path: Path) -> None:
    engine = store_engine(tmp_path / "store.db")
    settings = make_settings()
    store = generate_store(default_sources(), settings)
    seed_store(store, engine, config_hash=config_fingerprint(settings))
    first = store_aggregates(engine)

    # Force the reload path (marker removed); determinism must reproduce the
    # exact same row counts and aggregates, never append.
    with engine.begin() as connection:
        connection.execute(SEED_MARKER_TABLE.delete())
    assert seed_store(store, engine, config_hash=config_fingerprint(settings)) == "reloaded"
    assert store_aggregates(engine) == first
    engine.dispose()


def test_failed_reload_rolls_back_completely(tmp_path: Path) -> None:
    engine = store_engine(tmp_path / "store.db")
    good_settings = make_settings(datagen_seed=11)
    good = generate_store(default_sources(), good_settings)
    seed_store(good, engine, config_hash=config_fingerprint(good_settings))
    intact_counts = table_counts(engine)
    intact_aggregates = store_aggregates(engine)

    with pytest.raises(UpstreamUnavailableError):
        seed_store(
            _broken_store(seed=5),
            engine,
            config_hash="hash-of-a-broken-config",
            chunk_rows=2,
        )
    assert table_counts(engine) == intact_counts
    assert store_aggregates(engine) == intact_aggregates
    with engine.connect() as connection:
        marker = connection.execute(sa.select(SEED_MARKER_TABLE.c.config_hash)).scalar_one()
    assert marker == config_fingerprint(good_settings)
    engine.dispose()


def test_reduced_scale_load_within_budget_on_chunked_path(tmp_path: Path) -> None:
    # A 50k-transaction load at ~38 per customer (inside the 40 bound, with
    # the headroom the per-plan integer allocation needs).
    sources = default_sources(customers=1300, transactions=50_000, locations=900)
    store = generate_store(sources, make_settings())
    assert len(store.transactions) == 50_000
    engine = store_engine(tmp_path / "bulk.db")

    executions: list[tuple[str, bool]] = []

    def record(
        connection: sa.Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        executions.append((statement, executemany))

    sa.event.listen(engine, "before_cursor_execute", record)
    try:
        started = time.monotonic()
        assert seed_store(store, engine, config_hash="bulk-hash") == "reloaded"
        elapsed = time.monotonic() - started
    finally:
        sa.event.remove(engine, "before_cursor_execute", record)

    assert elapsed < 30.0, f"50k-row load took {elapsed:.1f}s"
    transaction_inserts = [
        executemany
        for statement, executemany in executions
        if statement.startswith("INSERT INTO transactions")
    ]
    expected_chunks = 50_000 // INSERT_CHUNK_ROWS + bool(50_000 % INSERT_CHUNK_ROWS)
    assert len(transaction_inserts) == expected_chunks
    assert all(transaction_inserts), "per-row ORM-style inserts are forbidden"
    assert table_counts(engine)["transactions"] == 50_000
    engine.dispose()


def test_postgres_dialect_selects_the_copy_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    copied: list[str] = []

    class PostgresDialect:
        name = "postgresql"

    class PostgresConnection:
        dialect = PostgresDialect()

        def execute(self, *args: object, **kwargs: object) -> None:
            message = "the chunked path must not run on the postgresql dialect"
            raise AssertionError(message)

    monkeypatch.setattr(
        "datagen.load._copy_insert",
        lambda connection, table, frame: copied.append(table.name),
    )
    store = generate_store(default_sources(), make_settings())
    connection = cast(sa.Connection, PostgresConnection())
    _bulk_insert(connection, TRANSACTIONS_TABLE, store.transactions, chunk_rows=10)
    _bulk_insert(connection, CUSTOMERS_TABLE, store.customers, chunk_rows=10)
    assert copied == ["transactions", "customers"]


def test_copy_statement_quotes_mixed_case_columns() -> None:
    store = generate_store(default_sources(), make_settings())
    columns = _insert_columns(CUSTOMERS_TABLE, store.customers)
    statement = _copy_statement(CUSTOMERS_TABLE, columns)
    assert statement.startswith('COPY customers ("CustomerID"')
    assert '"BillingCycleStart"' in statement
    assert statement.endswith("FROM STDIN WITH (FORMAT csv)")
    assert '"id"' not in statement


def test_copy_field_serialization() -> None:
    assert _copy_field(None) == ""
    assert _copy_field(12.5) == repr(12.5)
    assert _copy_field(7) == "7"
    assert _copy_field(date(2020, 1, 31)) == "2020-01-31"
    assert _copy_field("Service Quality") == "Service Quality"


def test_config_fingerprint_tracks_generation_settings() -> None:
    base = make_settings()
    assert config_fingerprint(base) == config_fingerprint(make_settings())
    changed: list[DatagenSettings] = [
        make_settings(datagen_seed=99),
        make_settings(qoe_churn_coupling=0.9),
        make_settings(datagen_max_tx_per_customer=41),
    ]
    for settings in changed:
        assert config_fingerprint(settings) != config_fingerprint(base)
