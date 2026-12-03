"""Typed input and output models for the frozen data-fetch MCP contract."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from common.models import CommonModel

Entity = Literal["customers", "billing_cycles", "transactions", "qoe_samples", "predictions"]
FieldAlias = Literal[
    "customer_id",
    "transaction_id",
    "billing_cycle_id",
    "qoe_sample_id",
    "prediction_id",
    "scoring_run_id",
    "plan_type",
    "dollar_weight",
    "region_id",
    "billing_cycle_start",
    "total_bill_amount",
    "churn_features",
    "fraud_features",
    "qoe_features",
    "model_type",
    "class_id",
    "is_fraud",
    "score",
    "model_version",
]
ScalarValue = str | int | float | bool | None
_FilterValues = Annotated[list[ScalarValue], Field(min_length=1, max_length=100)]
FilterValue = ScalarValue | _FilterValues

ENTITY_VALUES: tuple[str, ...] = (
    "customers",
    "billing_cycles",
    "transactions",
    "qoe_samples",
    "predictions",
)
FIELD_ALIAS_VALUES: tuple[str, ...] = (
    "customer_id",
    "transaction_id",
    "billing_cycle_id",
    "qoe_sample_id",
    "prediction_id",
    "scoring_run_id",
    "plan_type",
    "dollar_weight",
    "region_id",
    "billing_cycle_start",
    "total_bill_amount",
    "churn_features",
    "fraud_features",
    "qoe_features",
    "model_type",
    "class_id",
    "is_fraud",
    "score",
    "model_version",
)

_EntityInput = Annotated[
    str,
    Field(
        min_length=1,
        max_length=32,
        json_schema_extra={"enum": list(ENTITY_VALUES)},
    ),
]
_AliasInput = Annotated[
    str,
    Field(
        min_length=1,
        max_length=32,
        description=(
            "Public field alias. Valid aliases depend on entity; region_id is valid for "
            "customers and qoe_samples."
        ),
        json_schema_extra={"enum": list(FIELD_ALIAS_VALUES)},
    ),
]
_StableId = Annotated[str, Field(min_length=1, max_length=200)]


class FilterInput(CommonModel):
    """One comparison on a public field alias."""

    field: _AliasInput
    operator: Annotated[
        str,
        Field(
            description="Comparison operator; use eq for an exact region_id match.",
            json_schema_extra={"enum": ["eq", "in", "gte", "lte"]},
        ),
    ]
    value: FilterValue = Field(description="Typed scalar compared with the selected operator.")


class SortInput(CommonModel):
    """One public alias and sort direction."""

    field: _AliasInput
    direction: Annotated[
        str,
        Field(description="Sort direction.", json_schema_extra={"enum": ["asc", "desc"]}),
    ]


class FetchCustomerDataInput(CommonModel):
    """Bounded, typed arguments accepted by the service client."""

    entity: _EntityInput
    ids: list[_StableId] | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        json_schema_extra={"uniqueItems": True},
    )
    field_aliases: list[_AliasInput] | None = Field(
        default=None,
        max_length=19,
        json_schema_extra={"uniqueItems": True},
    )
    filters: list[FilterInput] | None = Field(
        default=None,
        min_length=1,
        max_length=10,
    )
    sort: SortInput | None = None
    limit: int = Field(ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=1024)

    @model_validator(mode="after")
    def require_selector(self) -> "FetchCustomerDataInput":
        if self.ids is None and self.filters is None:
            raise ValueError("Provide at least one of ids or filters.")
        if self.ids is not None and len(self.ids) != len(set(self.ids)):
            raise ValueError("ids must contain unique values.")
        if self.field_aliases is not None and len(self.field_aliases) != len(
            set(self.field_aliases)
        ):
            raise ValueError("field_aliases must contain unique values.")
        return self


class FetchRecord(CommonModel):
    """One entity-scoped record with public aliases only."""

    entity: Entity
    record_id: str = Field(min_length=1)
    attributes: dict[FieldAlias, ScalarValue | dict[str, ScalarValue]]


class FetchCustomerDataOutput(CommonModel):
    """Bounded typed result with an opaque cursor for the next page."""

    records: list[FetchRecord] = Field(max_length=100)
    next_cursor: str | None = Field(max_length=1024)


class RegionChurnSummaryInput(CommonModel):
    """Exact region and run identifiers for a deterministic churn summary."""

    region_id: str = Field(min_length=1, max_length=64)
    scoring_run_id: UUID


class RegionChurnClassCount(CommonModel):
    """One raw churn class with its customer count and dollar weight."""

    class_id: int
    customer_count: int = Field(ge=0)
    dollar_weight_sum: float = Field(ge=0)


class RegionChurnCustomer(CommonModel):
    """One highest-dollar-weight customer in the summarized region."""

    customer_id: str = Field(min_length=1, max_length=200)
    class_id: int
    dollar_weight: float = Field(ge=0)


class RegionChurnSummaryOutput(CommonModel):
    """Deterministic joined summary for one region and scoring run."""

    region_id: str = Field(min_length=1, max_length=64)
    scoring_run_id: UUID
    model_type: Literal["churn"]
    customer_count: int = Field(ge=0)
    class_counts: list[RegionChurnClassCount]
    total_dollar_weight: float = Field(ge=0)
    top_customers: list[RegionChurnCustomer] = Field(max_length=3)
