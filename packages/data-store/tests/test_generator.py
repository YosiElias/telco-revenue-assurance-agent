from __future__ import annotations

from pathlib import Path

from telco_data_store.generator import (
    _rafm_observed,
    generate_customers,
    iter_transactions,
    iter_transactions_from_factory,
)
from telco_data_store.sources import iter_local_csv

FIXTURES = Path(__file__).parent / "fixtures"


def _store(coupling: float):
    customers, billing, qoe = generate_customers(
        iter_local_csv(FIXTURES / "churn.csv"),
        iter_local_csv(FIXTURES / "qoe.csv"),
        random_seed=42,
        qoe_churn_coupling=coupling,
        customer_plan_types={"C1": "prepaid", "C2": "postpaid"},
    )
    transactions = list(
        iter_transactions(iter_local_csv(FIXTURES / "rafm.csv"), customers, random_seed=42)
    )
    return customers, billing, qoe, transactions


def test_dollar_weight_and_latest_cycle_use_all_billing_rows() -> None:
    customers, billing, _, _ = _store(coupling=0)
    by_customer = {customer.customer_id: customer for customer in customers}
    assert float(by_customer["C1"].dollar_weight) == 50.0
    assert float(by_customer["C2"].dollar_weight) == 50.0
    assert len(billing) == 4
    assert {float(row.total_bill_amount) for row in billing} == {20.0, 30.0, 70.0, 80.0}
    assert by_customer["C1"].latest_total_bill_amount == 80
    assert by_customer["C1"].latest_has_churned is True
    assert by_customer["C2"].latest_has_churned is False


def test_coordinates_regions_and_regional_consistency_are_deterministic() -> None:
    customers, _, qoe, _ = _store(coupling=1)
    original_coordinates = {(row.latitude, row.longitude) for row in qoe}
    assigned_coordinates = {(customer.latitude, customer.longitude) for customer in customers}
    assert assigned_coordinates <= original_coordinates
    by_region: dict[str, list] = {}
    for customer in customers:
        by_region.setdefault(customer.region, []).append(customer)
    assert len(by_region) == 2
    for same_region in by_region.values():
        assert len({customer.season for customer in same_region}) == 1
        assert len({customer.weather for customer in same_region}) == 1
    first = _store(coupling=1)
    assert [(customer.latitude, customer.longitude) for customer in first[0]] == [
        (customer.latitude, customer.longitude) for customer in customers
    ]


def test_coupling_changes_assignment_without_changing_labels() -> None:
    coupled = _store(coupling=1)
    uniform = _store(coupling=0)
    coupled_by_id = {customer.customer_id: customer for customer in coupled[0]}
    uniform_by_id = {customer.customer_id: customer for customer in uniform[0]}
    assert coupled_by_id["C1"].region == "0:0"
    assert coupled_by_id["C2"].region == "10:10"
    assert coupled_by_id["C1"].latest_has_churned == uniform_by_id["C1"].latest_has_churned
    assert coupled_by_id["C2"].latest_has_churned == uniform_by_id["C2"].latest_has_churned


def test_upstream_rafm_transactions_are_plan_consistent_and_stably_identified() -> None:
    customers, _, _, transactions = _store(coupling=1)
    customer_plans = {customer.customer_id: customer.plan_type for customer in customers}
    assert all("Plan_Type" not in customer.source_payload for customer in customers)
    assert set(customer_plans.values()) == {"prepaid", "postpaid"}
    assert [transaction.mobile_wallet_use for transaction in transactions] == [
        False,
        True,
        True,
        False,
    ]
    assert len(transactions) == 4
    assert [transaction.transaction_id for transaction in transactions] == [
        "rafm-000000001",
        "rafm-000000002",
        "rafm-000000003",
        "rafm-000000004",
    ]
    for transaction in transactions:
        assert transaction.plan_type == customer_plans[transaction.customer_id]
    assert {transaction.customer_id for transaction in transactions} == {"C1", "C2"}


def test_rafm_factory_observes_all_required_fields_from_one_shot_iterators() -> None:
    rows = list(iter_local_csv(FIXTURES / "rafm.csv"))

    def one_shot_factory():
        return iter(rows)

    observed = _rafm_observed(one_shot_factory())
    required_fields = {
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
    assert set(observed) == required_fields
    assert all(
        any(value is not None and value.strip() for value in values) for values in observed.values()
    )
    assert observed["mobile_wallet_use"] == ["false", "true", "true", "false"]

    customers, _, _, _ = _store(coupling=1)
    transactions = list(iter_transactions_from_factory(one_shot_factory, customers, random_seed=42))
    assert [transaction.mobile_wallet_use for transaction in transactions] == [
        False,
        True,
        True,
        False,
    ]
