from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from telco_data_store.fetch import create_customer_data_fetcher
from telco_data_store.seed import SeedRunner
from telco_data_store.settings import SeedSettings, full_seed_settings


def _database_url() -> str:
    return os.environ.get(
        "TELCO_DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/telco"
    )


def _seed_settings(args: argparse.Namespace) -> SeedSettings:
    if args.profile == "full":
        return full_seed_settings(args.database_url)
    return SeedSettings(
        database_url=args.database_url,
        churn_source={
            "profile": "fixture",
            "local_path": args.churn_path,
        },
        qoe_source={
            "profile": "fixture",
            "local_path": args.qoe_path,
        },
        rafm_source={
            "profile": "fixture",
            "local_path": args.rafm_path,
        },
        profile="fixture",
        random_seed=args.random_seed,
        qoe_churn_coupling=args.qoe_churn_coupling,
        schema_wait_timeout_seconds=args.schema_wait_timeout_seconds,
        batch_size=args.batch_size,
    )


def migrate() -> None:
    parser = argparse.ArgumentParser(description="Apply telco data-store migrations")
    parser.add_argument("--database-url", default=_database_url())
    args = parser.parse_args()
    package_root = Path(__file__).resolve().parents[2]
    alembic_config = Config(str(package_root / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(package_root / "migrations"))
    alembic_config.set_main_option("sqlalchemy.url", args.database_url)
    command.upgrade(alembic_config, "head")


def seed() -> None:
    parser = argparse.ArgumentParser(description="Seed the synthetic telco data store")
    parser.add_argument("--database-url", default=_database_url())
    parser.add_argument("--profile", choices=("full", "fixture"), default="full")
    parser.add_argument("--churn-path")
    parser.add_argument("--qoe-path")
    parser.add_argument("--rafm-path")
    parser.add_argument("--random-seed", type=int, default=42)
    parser.add_argument("--qoe-churn-coupling", type=float, default=0.75)
    parser.add_argument("--schema-wait-timeout-seconds", type=int, default=300)
    parser.add_argument("--batch-size", type=int, default=5_000)
    args = parser.parse_args()
    if args.profile == "fixture":
        missing = [
            name
            for name, value in (
                ("--churn-path", args.churn_path),
                ("--qoe-path", args.qoe_path),
                ("--rafm-path", args.rafm_path),
            )
            if not value
        ]
        if missing:
            parser.error(f"fixture profile requires {', '.join(missing)}")
    args.database_url = args.database_url or _database_url()
    settings = _seed_settings(args)
    runner = SeedRunner(settings)

    async def run() -> None:
        try:
            summary = await runner.run()
            print(json.dumps(summary.__dict__, sort_keys=True))
        finally:
            await runner.close()

    asyncio.run(run())


def fetch() -> None:
    parser = argparse.ArgumentParser(description="Fetch synthetic telco customer data")
    parser.add_argument("--database-url", default=_database_url())
    parser.add_argument("customer_ids", nargs="+")
    parser.add_argument("--field", action="append", dest="fields")
    args = parser.parse_args()
    engine = create_async_engine(args.database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    fetcher = create_customer_data_fetcher(session_factory)

    async def run() -> None:
        try:
            result = await fetcher.fetch_customer_data(args.customer_ids, args.fields)
            print(result.model_dump_json(indent=2))
        finally:
            await engine.dispose()

    asyncio.run(run())
