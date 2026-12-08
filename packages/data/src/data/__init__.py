"""Data-access package: the entire application schema and the public data API.

Consumers (prediction tools, backend) import from here — never from a
submodule — and depend on the ``DataService`` protocol, the record DTOs and
the shipped in-memory fake. ORM model classes never appear in this namespace.
"""

from __future__ import annotations

from data.config import DatabaseSettings
from data.database import (
    DatabaseManager,
    get_database_manager,
    get_db,
    set_database_manager,
)
from data.fake import InMemoryDataService
from data.filters import CustomerFilters, parse_customer_filters
from data.records import (
    ChatMessageRecord,
    ChatMessageWrite,
    ChatSessionRecord,
    ChurnFeaturesRecord,
    CustomerLocationRecord,
    CustomerRecord,
    MetricsSummary,
    PredictionWrite,
    RegionQoe,
    ScoringRunRecord,
    ScoringStatus,
    TransactionRecord,
)
from data.service import DataService, SqlAlchemyDataService

__all__ = [
    "ChatMessageRecord",
    "ChatMessageWrite",
    "ChatSessionRecord",
    "ChurnFeaturesRecord",
    "CustomerFilters",
    "CustomerLocationRecord",
    "CustomerRecord",
    "DataService",
    "DatabaseManager",
    "DatabaseSettings",
    "InMemoryDataService",
    "MetricsSummary",
    "PredictionWrite",
    "RegionQoe",
    "ScoringRunRecord",
    "ScoringStatus",
    "SqlAlchemyDataService",
    "TransactionRecord",
    "get_database_manager",
    "get_db",
    "parse_customer_filters",
    "set_database_manager",
]
