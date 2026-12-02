from __future__ import annotations

import sys

from sqlalchemy import create_engine, inspect, text

from telco_data_store.cli import migrate


def test_migrations_apply_to_head_from_empty_database(tmp_path, monkeypatch) -> None:
    database_path = tmp_path / "telco.db"
    database_url = f"sqlite+pysqlite:///{database_path}"
    monkeypatch.setenv("TELCO_DATABASE_URL", database_url)
    monkeypatch.setattr(sys, "argv", ["telco-migrate"])

    migrate()

    engine = create_engine(database_url)
    try:
        inspector = inspect(engine)
        table_names = inspector.get_table_names()
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
    finally:
        engine.dispose()

    assert version == "0002"
    assert table_names.count("scoring_runs") == 1
