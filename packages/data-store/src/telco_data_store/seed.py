from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Column, MetaData, Table, delete, func, insert, select, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    create_async_engine,
)

from telco_data_store.generator import (
    RAFM_PLAN_FIELDS,
    CustomerRecord,
    SeedGenerationError,
    generate_customers,
    iter_transactions_from_factory,
)
from telco_data_store.models import Base, Customer, TelcoTransaction
from telco_data_store.settings import SeedSettings
from telco_data_store.sources import RawSourceRow, SourceRecord, iter_source_rows, source_signature

STAGE_METADATA = MetaData()
_STAGE_TABLES: dict[str, Table] = {}


class SchemaNotReadyError(RuntimeError):
    pass


@dataclass(frozen=True)
class SeedRunSummary:
    run_key: str
    customer_count: int
    billing_cycle_count: int
    qoe_location_count: int
    transaction_count: int


def stage_table(table: Table) -> Table:
    stage_name = f"{table.name}_stage"
    if stage_name not in _STAGE_TABLES:
        _STAGE_TABLES[stage_name] = Table(
            stage_name,
            STAGE_METADATA,
            *[Column(column.name, column.type, nullable=True) for column in table.columns],
        )
    return _STAGE_TABLES[stage_name]


def run_key(settings: SeedSettings) -> str:
    payload = {
        "profile": settings.profile,
        "random_seed": settings.random_seed,
        "qoe_churn_coupling": settings.qoe_churn_coupling,
        "sources": [
            source_signature(settings.churn_source),
            source_signature(settings.qoe_source),
            source_signature(settings.rafm_source),
        ],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


async def wait_for_schema(engine: AsyncEngine, timeout_seconds: int) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    last_error: Exception | None = None
    while asyncio.get_running_loop().time() < deadline:
        try:
            async with engine.connect() as connection:
                version = await connection.scalar(text("SELECT version_num FROM alembic_version"))
                if version == "0002":
                    return
                last_error = SchemaNotReadyError(f"unexpected schema version: {version!r}")
        except Exception as error:
            last_error = error
        await asyncio.sleep(min(1.0, max(0.0, deadline - asyncio.get_running_loop().time())))
    raise SchemaNotReadyError(f"schema not ready after {timeout_seconds}s: {last_error}")


async def _create_stage_tables(connection: AsyncConnection) -> None:
    tables = [stage_table(Base.metadata.tables[name]) for name in Base.metadata.tables]
    await connection.run_sync(
        lambda sync_connection: STAGE_METADATA.create_all(
            sync_connection, tables=tables, checkfirst=True
        )
    )


async def _clear_stage_tables(connection: AsyncConnection) -> None:
    for table in reversed(list(_STAGE_TABLES.values())):
        await connection.execute(delete(table))


async def _insert_batches(
    connection: AsyncConnection, table: Table, rows: Iterable[dict[str, Any]], batch_size: int
) -> int:
    inserted = 0
    batch: list[dict[str, Any]] = []
    for row in rows:
        batch.append(row)
        if len(batch) == batch_size:
            await connection.execute(insert(table), batch)
            inserted += len(batch)
            batch.clear()
    if batch:
        await connection.execute(insert(table), batch)
        inserted += len(batch)
    return inserted


def _customer_row(record: CustomerRecord) -> dict[str, Any]:
    return asdict(record)


def _observed_rafm_plan_types(rows: Iterable[RawSourceRow]) -> list[str]:
    observed: dict[str, str] = {}
    for row in rows:
        value = SourceRecord(row).get(*RAFM_PLAN_FIELDS)
        if value is not None:
            observed.setdefault(value.casefold(), value)
    if not observed:
        raise SeedGenerationError("RAFM source has no observed Plan_Type values")
    return list(observed.values())


def _customer_plan_types(customer_ids: Sequence[str], plan_types: Sequence[str]) -> dict[str, str]:
    if not customer_ids:
        raise SeedGenerationError("churn source has no customer IDs")
    if len(plan_types) > len(customer_ids):
        raise SeedGenerationError(
            f"cannot assign {len(plan_types)} RAFM plan types to "
            f"{len(customer_ids)} churn customers"
        )
    return {
        customer_id: plan_types[index % len(plan_types)]
        for index, customer_id in enumerate(customer_ids)
    }


class SeedRunner:
    def __init__(self, settings: SeedSettings, engine: AsyncEngine | None = None):
        self.settings = settings
        self.engine = engine or create_async_engine(settings.database_url)

    async def run(self) -> SeedRunSummary:
        await wait_for_schema(self.engine, self.settings.schema_wait_timeout_seconds)
        churn_rows = list(iter_source_rows(self.settings.churn_source))
        customer_ids = list(
            dict.fromkeys(
                customer_id
                for customer_id in (
                    SourceRecord(row).get("customer_id", "customerid") for row in churn_rows
                )
                if customer_id is not None
            )
        )
        plan_types = _customer_plan_types(
            customer_ids, _observed_rafm_plan_types(iter_source_rows(self.settings.rafm_source))
        )
        customers, billing_cycles, qoe_locations = generate_customers(
            churn_rows,
            iter_source_rows(self.settings.qoe_source),
            self.settings.random_seed,
            self.settings.qoe_churn_coupling,
            customer_plan_types=plan_types,
        )

        def rafm_row_factory():
            return iter_source_rows(self.settings.rafm_source)

        async with self.engine.begin() as connection:
            await _create_stage_tables(connection)
            await _clear_stage_tables(connection)

        customer_stage = stage_table(Customer.__table__)
        billing_stage = stage_table(Base.metadata.tables["billing_cycles"])
        qoe_stage = stage_table(Base.metadata.tables["qoe_locations"])
        transaction_stage = stage_table(TelcoTransaction.__table__)
        async with self.engine.begin() as connection:
            await _insert_batches(
                connection, customer_stage, map(_customer_row, customers), self.settings.batch_size
            )
        async with self.engine.begin() as connection:
            await _insert_batches(
                connection, billing_stage, map(asdict, billing_cycles), self.settings.batch_size
            )
        async with self.engine.begin() as connection:
            await _insert_batches(
                connection, qoe_stage, map(asdict, qoe_locations), self.settings.batch_size
            )
        async with self.engine.begin() as connection:
            transaction_count = await _insert_batches(
                connection,
                transaction_stage,
                map(
                    asdict,
                    iter_transactions_from_factory(
                        rafm_row_factory, customers, self.settings.random_seed
                    ),
                ),
                self.settings.batch_size,
            )

        key = run_key(self.settings)
        async with self.engine.begin() as connection:
            await connection.execute(delete(TelcoTransaction))
            await connection.execute(delete(Base.metadata.tables["billing_cycles"]))
            await connection.execute(delete(Customer))
            await connection.execute(delete(Base.metadata.tables["qoe_locations"]))
            await connection.execute(delete(Base.metadata.tables["seed_runs"]))
            for active_name in (
                "customers",
                "billing_cycles",
                "qoe_locations",
                "transactions",
            ):
                active = Base.metadata.tables[active_name]
                stage = stage_table(active)
                column_names = [column.name for column in active.columns]
                await connection.execute(
                    active.insert().from_select(
                        column_names,
                        select(*[stage.columns[name] for name in column_names]),
                    )
                )
            await connection.execute(
                insert(Base.metadata.tables["seed_runs"]),
                {
                    "run_key": key,
                    "profile": self.settings.profile,
                    "random_seed": self.settings.random_seed,
                    "qoe_churn_coupling": self.settings.qoe_churn_coupling,
                    "customer_count": len(customers),
                    "billing_cycle_count": len(billing_cycles),
                    "qoe_location_count": len(qoe_locations),
                    "transaction_count": transaction_count,
                    "completed_at": datetime.now(UTC),
                },
            )
        return SeedRunSummary(
            run_key=key,
            customer_count=len(customers),
            billing_cycle_count=len(billing_cycles),
            qoe_location_count=len(qoe_locations),
            transaction_count=transaction_count,
        )

    async def count(self, table_name: str) -> int:
        async with self.engine.connect() as connection:
            return int(
                await connection.scalar(
                    select(func.count()).select_from(Base.metadata.tables[table_name])
                )
            )

    async def close(self) -> None:
        await self.engine.dispose()
