"""Whitelist enforcement (ac-2) and filter compilation tests.

Unknown field or filter names must raise the application validation error
from ``common.errors`` — never an ``AttributeError``, never generated SQL.
The zero-query assertions prove validation happens before any statement
reaches the database; the compiled-clause assertions prove every filter is
a parameterized ORM expression.
"""

from __future__ import annotations

import pytest
from conftest import QueryCounter
from pydantic import ValidationError as PydanticValidationError

from common.errors import ValidationError
from data import CustomerFilters, SqlAlchemyDataService, parse_customer_filters
from data.filters import CUSTOMER_FILTER_NAMES, build_customer_clauses


class TestFieldWhitelist:
    async def test_unknown_customer_field_raises_validation_error(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        with pytest.raises(ValidationError) as excinfo:
            await service.fetch_customers(["C-100"], fields=["CustomerID", "bogus"])
        assert "bogus" in str(excinfo.value)

    async def test_unknown_field_raises_no_query(
        self,
        service: SqlAlchemyDataService,
        seeded: None,
        query_counter: QueryCounter,
    ) -> None:
        with pytest.raises(ValidationError):
            await service.fetch_customers(["C-100"], fields=["nope"])
        assert query_counter.selects == 0

    async def test_unknown_transaction_field_raises_validation_error(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        with pytest.raises(ValidationError) as excinfo:
            await service.fetch_transactions([1], fields=["Totally_Made_Up"])
        assert "Totally_Made_Up" in str(excinfo.value)

    async def test_unknown_field_in_by_customer_fetch_raises(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        with pytest.raises(ValidationError):
            await service.fetch_transactions_by_customer(["C-100"], fields=["ghost"])

    async def test_unknown_field_in_search_raises(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        with pytest.raises(ValidationError):
            await service.search_customers(CustomerFilters(region="region-01"), fields=["phantom"])

    async def test_validation_error_is_not_an_attribute_error(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        # The failure mode the contract forbids: a raw AttributeError (or
        # generated SQL) from an unvalidated name reaching the ORM.
        with pytest.raises(ValidationError):
            await service.fetch_customers(["C-100"], fields=["__class__"])


class TestFilterWhitelist:
    def test_parse_unknown_filter_key_raises_validation_error(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            parse_customer_filters({"region": "region-07", "bogus": 1})
        assert "bogus" in str(excinfo.value)

    def test_parse_builds_the_model_from_trusted_shapes(self) -> None:
        filters = parse_customer_filters(
            {"region": "region-07", "churn_label": 1, "customer_ids": ["C-1"]}
        )
        assert filters == CustomerFilters(region="region-07", churn_label=1, customer_ids=["C-1"])

    def test_parse_rejects_non_binary_churn_label(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            parse_customer_filters({"churn_label": 2})
        assert "churn_label" in str(excinfo.value)

    def test_direct_construction_rejects_unknown_keys(self) -> None:
        # The model boundary itself also rejects unknown keys (pydantic's
        # error, not the application's — the documented path for untrusted
        # input is parse_customer_filters).
        with pytest.raises(PydanticValidationError):
            CustomerFilters(region="region-07", bogus="x")  # type: ignore[call-arg]

    def test_binary_churn_labels_are_accepted(self) -> None:
        assert CustomerFilters(churn_label=0).churn_label == 0
        assert CustomerFilters(churn_label=1).churn_label == 1

    def test_frozen_filter_set_is_exactly_the_contract_four(self) -> None:
        assert (
            frozenset({"customer_ids", "region", "plan_type", "churn_label"})
            == CUSTOMER_FILTER_NAMES
        )


class TestParameterizedClauses:
    def test_region_clause_compiles_to_a_bound_parameter(self) -> None:
        clauses = build_customer_clauses(CustomerFilters(region="region-07"))
        compiled = str(clauses[0].compile())
        assert ":region" in compiled
        assert "region-07" not in compiled

    def test_plan_type_clause_compiles_to_a_bound_parameter(self) -> None:
        clauses = build_customer_clauses(CustomerFilters(plan_type="Postpaid"))
        compiled = str(clauses[0].compile())
        assert ":plan_type" in compiled
        assert "Postpaid" not in compiled

    def test_customer_ids_clause_is_an_in_expression(self) -> None:
        clauses = build_customer_clauses(CustomerFilters(customer_ids=["C-1", "C-2", "C-1"]))
        compiled = str(clauses[0].compile())
        assert "IN" in compiled.upper()
        assert "C-1" not in compiled

    def test_unset_filters_compile_to_no_clauses(self) -> None:
        assert build_customer_clauses(CustomerFilters()) == []
