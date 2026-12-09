"""Bounded waits and bounded retries: schema readiness, Job exit codes and
the HuggingFace download retry policy (datagen-ac-8, plus the seed-Job
gotchas for transient download failures).
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pandas as pd
import pytest
import sqlalchemy as sa
from _sources import (
    default_sources,
    empty_engine,
    make_db_settings,
    make_settings,
    store_engine,
    stub_loaders,
    table_counts,
)

import datagen.sources
from datagen.__main__ import run
from datagen.sources import fetch_source_frames
from datagen.wait import check_schema_ready, wait_for_schema


async def test_ready_store_passes_quickly(tmp_path: Path) -> None:
    engine = store_engine(tmp_path / "ready.db")
    assert check_schema_ready(engine, expected_migration_version="002")
    started = time.monotonic()
    await wait_for_schema(
        engine,
        timeout_seconds=5.0,
        poll_interval=0.05,
        expected_migration_version="002",
    )
    assert time.monotonic() - started < 4.0
    engine.dispose()


async def test_never_ready_times_out_bounded(tmp_path: Path) -> None:
    # Connects fine (sqlite file engine) but exposes no tables: the wait must
    # keep polling, not mistake connectivity for readiness.
    engine = empty_engine(tmp_path / "never-ready.db")
    started = time.monotonic()
    with pytest.raises(TimeoutError, match="store schema readiness"):
        await wait_for_schema(
            engine,
            timeout_seconds=0.4,
            poll_interval=0.05,
            expected_migration_version="002",
        )
    elapsed = time.monotonic() - started
    assert 0.35 <= elapsed < 2.0
    engine.dispose()


async def test_wrong_migration_version_keeps_polling(tmp_path: Path) -> None:
    engine = store_engine(tmp_path / "wrong-version.db")
    # The schema is fully present but stamped at a different head.
    with engine.begin() as connection:
        connection.execute(sa.text("UPDATE alembic_version SET version_num = '000'"))
    assert not check_schema_ready(engine, expected_migration_version="002")
    with pytest.raises(TimeoutError):
        await wait_for_schema(
            engine,
            timeout_seconds=0.3,
            poll_interval=0.05,
            expected_migration_version="002",
        )
    # The same store is ready for the version it actually carries.
    assert check_schema_ready(engine, expected_migration_version="000")
    engine.dispose()


async def test_wait_polls_until_the_schema_appears(tmp_path: Path) -> None:
    engine = empty_engine(tmp_path / "flip.db")
    started = time.monotonic()

    async def migrate_later() -> None:
        await asyncio.sleep(0.3)
        await asyncio.to_thread(store_engine, tmp_path / "flip.db")

    migration = asyncio.create_task(migrate_later())
    await wait_for_schema(
        engine,
        timeout_seconds=5.0,
        poll_interval=0.05,
        expected_migration_version="002",
    )
    await migration
    # Returning before the tables existed would prove a one-shot check; the
    # successful return cannot precede the migration by construction.
    assert time.monotonic() - started >= 0.3
    engine.dispose()


async def test_run_exits_zero_and_seeds_on_ready_store(tmp_path: Path) -> None:
    engine = store_engine(tmp_path / "job.db")
    sources = default_sources()
    exit_code = await run(
        make_settings(),
        make_db_settings(),
        engine=engine,
        loaders=stub_loaders(sources),
    )
    assert exit_code == 0
    counts = table_counts(engine)
    assert counts["customers"] == len(sources.churn)
    assert counts["transactions"] == len(sources.rafm)
    assert counts["seed_marker"] == 1
    # The re-run is a marker-keyed no-op.
    exit_code = await run(
        make_settings(),
        make_db_settings(),
        engine=engine,
        loaders=stub_loaders(sources),
    )
    assert exit_code == 0
    assert table_counts(engine) == counts
    engine.dispose()


async def test_run_exits_nonzero_when_schema_never_ready(tmp_path: Path) -> None:
    engine = empty_engine(tmp_path / "never-ready-job.db")
    exit_code = await run(
        make_settings(),
        make_db_settings(),
        engine=engine,
        loaders=stub_loaders(default_sources()),
        schema_wait_timeout_seconds=0.3,
        schema_wait_poll_seconds=0.05,
    )
    assert exit_code == 1
    engine.dispose()


async def test_hf_download_recovers_from_transient_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(datagen.sources, "HF_RETRY_BASE_DELAY_SECONDS", 0.01)
    monkeypatch.setattr(datagen.sources, "HF_RETRY_MAX_DELAY_SECONDS", 0.02)
    sources = default_sources()
    attempts: list[str] = []

    def flaky_churn(dataset_id: str) -> pd.DataFrame:
        attempts.append(dataset_id)
        if len(attempts) <= 2:
            message = "503 service unavailable"
            raise RuntimeError(message)
        return sources.churn

    frames = await fetch_source_frames(
        make_settings(),
        loaders={
            "churn": flaky_churn,
            "rafm": lambda _dataset_id: sources.rafm,
            "starlink": lambda _dataset_id: sources.starlink,
        },
    )
    assert len(attempts) == 3  # two transient failures, then success
    assert len(frames.churn) == len(sources.churn)


async def test_hf_download_exhausted_retries_exit_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(datagen.sources, "HF_RETRY_BASE_DELAY_SECONDS", 0.01)
    monkeypatch.setattr(datagen.sources, "HF_RETRY_MAX_DELAY_SECONDS", 0.02)

    def always_down(dataset_id: str) -> pd.DataFrame:
        message = "503 service unavailable"
        raise RuntimeError(message)

    engine = store_engine(tmp_path / "exhausted.db")
    exit_code = await run(
        make_settings(),
        make_db_settings(),
        engine=engine,
        loaders={
            "churn": always_down,
            "rafm": always_down,
            "starlink": always_down,
        },
    )
    assert exit_code == 1
    # Nothing was seeded.
    assert table_counts(engine)["customers"] == 0
    engine.dispose()
