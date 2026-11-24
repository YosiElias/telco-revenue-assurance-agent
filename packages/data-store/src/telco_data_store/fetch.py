from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from telco_data_store.models import Customer, TelcoTransaction

type JsonValue = str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]

CUSTOMER_FIELDS = frozenset(
    {
        "customer_id",
        "dollar_weight",
        "latitude",
        "longitude",
        "region",
        "season",
        "weather",
        "plan_type",
        "latest_billing_cycle_start",
        "latest_total_bill_amount",
        "latest_has_churned",
    }
)
TRANSACTION_FIELDS = frozenset(
    {
        "transaction_id",
        "customer_id",
        "call_duration",
        "data_usage",
        "sms_count",
        "roaming_indicator",
        "mobile_wallet_use",
        "plan_type",
        "cost",
        "cellular_location_distance",
        "personal_pin_used",
        "avg_call_duration",
        "avg_data_usage",
        "avg_cost",
        "fraud",
    }
)
ALL_FIELDS = CUSTOMER_FIELDS | TRANSACTION_FIELDS


class FieldValidationError(ValueError):
    pass


class CustomerDataResult(BaseModel):
    customers: list[dict[str, JsonValue]] = Field(default_factory=list)
    transactions: list[dict[str, JsonValue]] = Field(default_factory=list)


def _json_safe(value: Any) -> JsonValue:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool) or value is None):
        return value
    return str(value)


class CustomerDataFetcher:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self.session_factory = session_factory

    async def fetch_customer_data(
        self,
        customer_ids: Sequence[str],
        fields: Sequence[str] | None = None,
    ) -> CustomerDataResult:
        requested_fields = set(fields) if fields is not None else ALL_FIELDS
        invalid_fields = sorted(requested_fields - ALL_FIELDS)
        if invalid_fields:
            raise FieldValidationError(f"invalid field(s): {', '.join(invalid_fields)}")
        unique_ids = list(dict.fromkeys(customer_ids))
        if not unique_ids:
            return CustomerDataResult()

        async with self.session_factory() as session:
            customer_rows = (
                (
                    await session.scalars(
                        select(Customer).where(Customer.customer_id.in_(unique_ids))
                    )
                )
                .unique()
                .all()
            )
            transaction_rows = (
                (
                    await session.scalars(
                        select(TelcoTransaction).where(TelcoTransaction.customer_id.in_(unique_ids))
                    )
                )
                .unique()
                .all()
            )

        customer_by_id = {customer.customer_id: customer for customer in customer_rows}
        ordered_customers = [
            customer_by_id[customer_id]
            for customer_id in unique_ids
            if customer_id in customer_by_id
        ]
        ordered_transactions = sorted(
            transaction_rows, key=lambda transaction: transaction.source_row_number
        )
        customer_projection = requested_fields & CUSTOMER_FIELDS
        transaction_projection = requested_fields & TRANSACTION_FIELDS
        return CustomerDataResult(
            customers=[
                {
                    field: _json_safe(getattr(customer, field))
                    for field in sorted(customer_projection)
                }
                for customer in ordered_customers
            ],
            transactions=[
                {
                    field: _json_safe(getattr(transaction, field))
                    for field in sorted(transaction_projection)
                }
                for transaction in ordered_transactions
            ],
        )


def create_customer_data_fetcher(
    session_factory: async_sessionmaker[AsyncSession],
) -> CustomerDataFetcher:
    return CustomerDataFetcher(session_factory)


__all__ = [
    "ALL_FIELDS",
    "CUSTOMER_FIELDS",
    "CustomerDataFetcher",
    "CustomerDataResult",
    "FieldValidationError",
    "TRANSACTION_FIELDS",
    "create_customer_data_fetcher",
]
