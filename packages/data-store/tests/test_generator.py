from __future__ import annotations

from pathlib import Path

from telco_data_store.generator import generate_customers, iter_transactions
from telco_data_store.sources import iter_local_csv

FIXTURES = Path(__file__).parent / "fixtures"


def _store(coupling: float):
    customers, billing, qoe = generate_customers(
        iter_local_csv(FIXTURES / "churn.csv"),
        iter_local_csv(FIXTURES / "qoe.csv"),
        random_seed=42,
        qoe_churn_coupling=coupling,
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


def test_transactions_are_plan_consistent_and_stably_identified() -> None:
    customers, _, _, transactions = _store(coupling=1)
    customer_plans = {customer.customer_id: customer.plan_type for customer in customers}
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
