"""Settings tests (ac-7): DSN assembly, scheme pinning, startup failures.

Required ``POSTGRES_*`` variables fail at startup with an error naming the
missing variable — never at import. The DSN is assembled in exactly one
place as ``postgresql+asyncpg://`` (sync variant for Alembic), and a wrong
scheme fails fast instead of silently targeting a sync driver.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy.exc
from sqlalchemy.engine import make_url

from data.config import ASYNC_DRIVER, SYNC_DRIVER, DatabaseSettings

REQUIRED_VARIABLES = (
    ("POSTGRES_HOST", "pgvector"),
    ("POSTGRES_PORT", "5432"),
    ("POSTGRES_DB", "revenue_assurance"),
    ("POSTGRES_USER", "app"),
    ("POSTGRES_PASSWORD", "trustno1"),
)


def _clear_database_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, _ in REQUIRED_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def _set_all_but(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    _clear_database_env(monkeypatch)
    for name, value in REQUIRED_VARIABLES:
        if name != missing:
            monkeypatch.setenv(name, value)


def _settings(monkeypatch: pytest.MonkeyPatch) -> DatabaseSettings:
    # Neutral CWD so a developer's .env cannot leak into the test process.
    monkeypatch.chdir(Path("/"))
    for name, value in REQUIRED_VARIABLES:
        monkeypatch.setenv(name, value)
    return DatabaseSettings()


class TestDatabaseSettings:
    @pytest.mark.parametrize(
        ("missing_name", "missing_field"),
        [
            ("POSTGRES_HOST", "postgres_host"),
            ("POSTGRES_PORT", "postgres_port"),
            ("POSTGRES_DB", "postgres_db"),
            ("POSTGRES_USER", "postgres_user"),
            ("POSTGRES_PASSWORD", "postgres_password"),
        ],
    )
    def test_missing_required_variable_fails_naming_it(
        self, monkeypatch: pytest.MonkeyPatch, missing_name: str, missing_field: str
    ) -> None:
        _set_all_but(monkeypatch, missing_name)
        with pytest.raises(Exception) as excinfo:
            DatabaseSettings()
        assert missing_field in str(excinfo.value)

    def test_all_variables_present_constructs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        settings = _settings(monkeypatch)
        assert settings.postgres_host == "pgvector"
        assert settings.postgres_port == 5432
        assert settings.postgres_db == "revenue_assurance"
        assert settings.postgres_user == "app"
        assert settings.postgres_password == "trustno1"

    def test_empty_password_when_present_is_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _clear_database_env(monkeypatch)
        for name, value in REQUIRED_VARIABLES:
            if name != "POSTGRES_PASSWORD":
                monkeypatch.setenv(name, value)
        monkeypatch.setenv("POSTGRES_PASSWORD", "")
        settings = DatabaseSettings()
        assert settings.postgres_password == ""
        assert make_url(settings.async_dsn).password == ""

    def test_async_dsn_is_asyncpg_end_to_end(self, monkeypatch: pytest.MonkeyPatch) -> None:
        dsn = _settings(monkeypatch).async_dsn
        assert dsn.startswith(f"{ASYNC_DRIVER}://")
        url = make_url(dsn)
        assert url.drivername == ASYNC_DRIVER
        assert (url.host, url.port, url.database) == (
            "pgvector",
            5432,
            "revenue_assurance",
        )
        assert (url.username, url.password) == ("app", "trustno1")

    def test_sync_dsn_is_the_psycopg2_variant(self, monkeypatch: pytest.MonkeyPatch) -> None:
        dsn = _settings(monkeypatch).sync_dsn
        assert dsn.startswith(f"{SYNC_DRIVER}://")
        assert make_url(dsn).drivername == SYNC_DRIVER

    def test_password_with_reserved_characters_round_trips(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _settings(monkeypatch)
        monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss/w:rd?q=1")
        url = make_url(DatabaseSettings().async_dsn)
        assert url.password == "p@ss/w:rd?q=1"

    def test_pool_knobs_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        settings = _settings(monkeypatch)
        assert settings.db_pool_size == 8
        assert settings.db_max_overflow == 8
        assert settings.db_statement_timeout == 60000

    def test_expected_migration_version_defaults_to_002(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert _settings(monkeypatch).expected_migration_version == "002"


class TestSchemePinning:
    def test_wrong_scheme_fails_fast_at_engine_creation(self) -> None:
        # Why assembly pins +asyncpg: a plain postgresql:// DSN never yields
        # a working async engine — it fails loudly at engine creation (no
        # async driver: SQLAlchemy resolves the bare scheme to a sync
        # psycopg dialect) instead of silently targeting one.
        from sqlalchemy.ext.asyncio import create_async_engine

        with pytest.raises((sqlalchemy.exc.InvalidRequestError, ModuleNotFoundError)):
            create_async_engine("postgresql://app:pw@localhost:5432/db")


class TestModuleImport:
    """ac-7: import succeeds with no environment; startup fails loudly."""

    def _run(self, code: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("POSTGRES_", "DB_"))
        }
        return subprocess.run(  # noqa: S603 — fixed interpreter, fixed code
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            env=env,
            cwd=tmp_path,
            check=False,
        )

    def test_import_succeeds_without_any_environment(self, tmp_path: Path) -> None:
        result = self._run("import data", tmp_path)
        assert result.returncode == 0, result.stderr

    def test_startup_failure_names_the_missing_variable(self, tmp_path: Path) -> None:
        result = self._run(
            "from data.config import DatabaseSettings; DatabaseSettings()",
            tmp_path,
        )
        assert result.returncode != 0
        combined = result.stderr + result.stdout
        assert "postgres_host" in combined
        assert "Field required" in combined
