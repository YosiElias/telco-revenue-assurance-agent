"""Database settings — the single place the DSN is assembled.

The async DSN (``postgresql+asyncpg://``) and the sync Alembic variant
(``postgresql+psycopg2://``) are both derived here from the ``POSTGRES_*``
environment variables; no other module builds or rewrites a DSN. Assembly
goes through ``sqlalchemy.URL.create``, so credentials with reserved
characters are quoted correctly instead of being spliced into a string.

All five ``POSTGRES_*`` variables are required: the class is instantiated
inside startup code (never at import), and a missing variable fails there
with an error naming it. ``POSTGRES_PASSWORD`` may be present but empty.
"""

from __future__ import annotations

from sqlalchemy import URL

from common.settings import BaseAppSettings

ASYNC_DRIVER = "postgresql+asyncpg"
SYNC_DRIVER = "postgresql+psycopg2"


class DatabaseSettings(BaseAppSettings):
    """Connection and pool settings for the analytical store."""

    postgres_host: str
    postgres_port: int
    postgres_db: str
    postgres_user: str
    postgres_password: str

    db_pool_size: int = 8
    db_max_overflow: int = 8
    db_statement_timeout: int = 60000  # milliseconds
    expected_migration_version: str = "001"

    @property
    def async_dsn(self) -> str:
        """Application DSN: ``postgresql+asyncpg://`` end to end."""
        return self._url(ASYNC_DRIVER).render_as_string(hide_password=False)

    @property
    def sync_dsn(self) -> str:
        """Alembic's sync DSN (the same parts, psycopg2 driver)."""
        return self._url(SYNC_DRIVER).render_as_string(hide_password=False)

    def _url(self, drivername: str) -> URL:
        return URL.create(
            drivername=drivername,
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )
