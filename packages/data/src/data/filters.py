"""Whitelisted structured customer filters.

Filters compile to parameterized ORM where-clauses only — never raw SQL,
never LLM-generated SQL. The four keys on :class:`CustomerFilters` are the
frozen filter set from ``contracts/data-api.md``; unknown filter names raise
:class:`common.errors.ValidationError` (via :func:`parse_customer_filters`,
the documented path for untrusted input), never an ``AttributeError`` and
never generated SQL.

``churn_label`` uses latest-cycle semantics: it matches customers whose
LATEST billing-cycle row carries that label, per the PRD's churn-scoring
rule (max ``BillingCycleStart`` per ``CustomerID``, ties by lowest id).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from pydantic import ValidationError as PydanticValidationError
from pydantic import field_validator

from common.errors import ValidationError
from common.models import BaseModel
from data.models import Customer

CUSTOMER_FILTER_NAMES = frozenset({"customer_ids", "region", "plan_type", "churn_label"})


class CustomerFilters(BaseModel):
    """Structured customer filters; all keys optional, unknown keys rejected."""

    customer_ids: list[str] | None = None
    region: str | None = None
    plan_type: str | None = None
    churn_label: int | None = None

    @field_validator("churn_label")
    @classmethod
    def _churn_label_is_binary(cls, value: int | None) -> int | None:
        if value is not None and value not in (0, 1):
            raise ValueError("churn_label must be 0 or 1 (latest-cycle label)")
        return value


def parse_customer_filters(data: Mapping[str, Any]) -> CustomerFilters:
    """Build filters from untrusted input (tool arguments, query params).

    Raises the application :class:`~common.errors.ValidationError` naming the
    offending key on unknown filter names or invalid values — the backend's
    tool layer maps it to a ``role: tool`` error result, and no SQL runs.
    """
    try:
        return CustomerFilters.model_validate(dict(data))
    except PydanticValidationError as exc:
        raise ValidationError(f"invalid customer filters: {exc}") from exc


def latest_cycle_subquery() -> sa.Subquery:
    """Window over all billing-cycle rows, carrying the per-customer rank.

    The window runs over the whole table so the projection is stable
    regardless of any outer filter; consumers add their own where-clauses on
    top (``rn == 1``, customer id lists, ...).
    """
    row_number = (
        sa.func.row_number()
        .over(
            partition_by=Customer.CustomerID,
            order_by=(Customer.BillingCycleStart.desc(), Customer.id.asc()),
        )
        .label("rn")
    )
    projection = sa.select(
        Customer.CustomerID,
        Customer.BillingCycleStart,
        Customer.PaymentStatus,
        Customer.PrimaryIssueType,
        Customer.SupportChannel,
        Customer.TotalBillAmount,
        Customer.CallMinutes,
        Customer.DataUsageGB,
        Customer.SMSCount,
        Customer.InternetSessions,
        Customer.LateFee,
        Customer.DiscountsApplied,
        Customer.SupportInteractionCount,
        Customer.ResolutionTimeMinutes,
        Customer.SatisfactionScore,
        Customer.EscalationFlag,
        Customer.Churn,
        Customer.region,
        Customer.dollar_weight,
        row_number,
    )
    return projection.subquery()


def latest_customer_subquery() -> sa.Subquery:
    """Exactly one row per customer: its latest billing cycle.

    The join-safe projection for per-customer attributes (region,
    dollar_weight, latest churn label) — joining the unfiltered window would
    multiply rows once per billing cycle.
    """
    latest = latest_cycle_subquery()
    return sa.select(latest).where(latest.c.rn == 1).subquery()


def build_customer_clauses(
    filters: CustomerFilters,
) -> list[sa.ColumnElement[bool]]:
    """Compile the whitelisted filters into parameterized where-clauses."""
    clauses: list[sa.ColumnElement[bool]] = []
    if filters.customer_ids is not None:
        # Deduplicated, order-preserving; chunking happens in the service.
        unique_ids = list(dict.fromkeys(filters.customer_ids))
        clauses.append(Customer.CustomerID.in_(unique_ids))
    if filters.region is not None:
        clauses.append(Customer.region == filters.region)
    if filters.plan_type is not None:
        clauses.append(Customer.plan_type == filters.plan_type)
    if filters.churn_label is not None:
        latest = latest_customer_subquery()
        latest_with_label = (
            sa.select(latest.c.CustomerID)
            .where(latest.c.Churn == filters.churn_label)
            .scalar_subquery()
        )
        clauses.append(Customer.CustomerID.in_(latest_with_label))
    return clauses


def dedupe(ids: Sequence[str]) -> list[str]:
    """First-occurrence-order deduplication of an id sequence."""
    return list(dict.fromkeys(ids))
