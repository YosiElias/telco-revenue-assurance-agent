"""Join integrity: bounds, per-customer constancy, dollar weight, verbatim
values, fills and distributions (datagen-ac-2, ac-3, ac-6) plus the
store-schema column contract.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pytest
from _sources import default_sources, make_settings

from common.errors import ValidationError
from datagen import generate_store
from datagen.join import PER_CUSTOMER_CONSTANT_COLUMNS

REPO_ROOT = Path(__file__).resolve().parents[3]

#: Generator-assigned per-customer constants on the customers table (the
#: schema notes pin these as constant per CustomerID).
CUSTOMER_CONSTANT_COLUMNS = (
    "latitude",
    "longitude",
    "region",
    "season",
    "weather",
    "plan_type",
    "dollar_weight",
)


def _schema_columns(table: str) -> set[str]:
    """The frozen contract's column names for one table (contracts/schema.sql)."""
    sql = (REPO_ROOT / "contracts" / "schema.sql").read_text(encoding="utf-8")
    match = re.search(rf"CREATE TABLE {table} \((.*?)\);", sql, re.DOTALL)
    assert match is not None, f"table {table} missing from contracts/schema.sql"
    names = set()
    for line in match.group(1).strip().splitlines():
        column_name = line.strip().split()[0].strip('"')
        if column_name != "CONSTRAINT":
            names.add(column_name)
    return names


def test_store_columns_match_the_frozen_schema_contract() -> None:
    store = generate_store(default_sources(), make_settings())
    # The identity primary keys are database-generated; generated frames
    # carry every other column the contract declares.
    assert set(store.customers.columns) == _schema_columns("customers") - {"id"}
    assert set(store.transactions.columns) == _schema_columns("transactions") - {"id"}


def test_every_transaction_maps_to_an_existing_customer() -> None:
    sources = default_sources()
    store = generate_store(sources, make_settings())
    known = set(store.customers["CustomerID"])
    assert len(known) > 0
    assert set(store.transactions["customer_id"]) <= known


def test_transaction_counts_bounded_and_all_rows_kept() -> None:
    sources = default_sources()
    store = generate_store(sources, make_settings())
    per_customer = store.transactions.groupby("customer_id").size()
    assert int(per_customer.max()) <= make_settings().datagen_max_tx_per_customer
    assert len(store.transactions) == len(sources.rafm)
    # All billing-cycle rows stay in the store.
    assert len(store.customers) == len(sources.churn)
    assert store.customers["CustomerID"].nunique() == sources.churn["CustomerID"].nunique()


def test_per_customer_constant_columns_are_single_valued() -> None:
    store = generate_store(default_sources(), make_settings())
    grouped = store.customers.groupby("CustomerID")
    for column in CUSTOMER_CONSTANT_COLUMNS:
        assert int(grouped[column].nunique().max()) == 1, column
    tx_grouped = store.transactions.groupby("customer_id")
    for column in PER_CUSTOMER_CONSTANT_COLUMNS:
        assert int(tx_grouped[column].nunique().max()) == 1, column


def test_plan_type_agrees_between_customers_and_transactions() -> None:
    store = generate_store(default_sources(), make_settings())
    tx_plan = store.transactions.groupby("customer_id")["Plan_Type"].first()
    mapped = store.customers["CustomerID"].map(tx_plan)
    agrees = store.customers["plan_type"] == mapped
    assert agrees.all()


def test_dollar_weight_is_cycle_mean_and_cycles_unchanged() -> None:
    sources = default_sources()
    store = generate_store(sources, make_settings())

    # A customer with several cycles and no missing bills in the source, so
    # the expected weight is the plain mean of the source's own values.
    churn = sources.churn
    sizes = churn.groupby("CustomerID").size()
    multi_cycle = set(sizes[sizes > 1].index)
    incomplete = set(
        churn["TotalBillAmount"]
        .isna()
        .groupby(churn["CustomerID"])
        .any()
        .pipe(lambda flags: flags[flags])
        .index
    )
    customer_id = str(sorted(multi_cycle - incomplete)[0])

    rows = store.customers[store.customers["CustomerID"] == customer_id]
    source_bills = churn.loc[churn["CustomerID"] == customer_id, "TotalBillAmount"]
    assert rows["dollar_weight"].nunique() == 1
    assert rows["dollar_weight"].iloc[0] == pytest.approx(float(source_bills.mean()))
    # Per-cycle bill values stay unchanged (a trained-on feature).
    assert rows["TotalBillAmount"].to_numpy() == pytest.approx(source_bills.to_numpy())


def test_churn_labels_and_source_features_are_verbatim() -> None:
    sources = default_sources()
    store = generate_store(sources, make_settings())

    # Churn labels: every cycle row keeps its source value, never rewritten.
    assert store.customers["Churn"].tolist() == sources.churn["HasChurned"].astype(int).tolist()

    # RAFM numeric features: row-for-row identical to the source (the
    # store's names are the source's names verbatim).
    for source_name, store_name in (
        ("Call_Duration", "Call_Duration"),
        ("Data_Usage", "Data_Usage"),
        ("Sms_Count", "Sms_Count"),
        ("Roaming_Indicator", "Roaming_Indicator"),
        ("MobileWallet_Use", "MobileWallet_Use"),
        ("Cost", "Cost"),
        ("Cellular_Location_Distance", "Cellular_Location_Distance"),
        ("Personal_Pin_Used", "Personal_Pin_Used"),
        ("Avg_Call_Duration", "Avg_Call_Duration"),
        ("Avg_Data_Usage", "Avg_Data_Usage"),
        ("Avg_Cost", "Avg_Cost"),
        ("Fraud", "Fraud"),
    ):
        assert store.transactions[store_name].tolist() == (sources.rafm[source_name].tolist()), (
            source_name
        )

    # Plan_Type keeps its original value wherever the source carried one
    # (empty values are the only filled entries).
    present = sources.rafm["Plan_Type"].astype("string").str.strip() != ""
    assert (
        store.transactions.loc[present, "Plan_Type"].tolist()
        == sources.rafm.loc[present, "Plan_Type"].tolist()
    )

    # Churn categoricals keep their source values wherever the source had one.
    for column in ("PaymentStatus", "PrimaryIssueType", "SupportChannel"):
        filled = sources.churn[column].astype("string").str.strip() != ""
        assert (
            store.customers.loc[filled, column].tolist()
            == sources.churn.loc[filled, column].tolist()
        ), column


def test_no_empty_required_fields() -> None:
    store = generate_store(default_sources(), make_settings())
    for frame in (store.customers, store.transactions):
        for column in frame.columns:
            values = frame[column]
            if pd.api.types.is_object_dtype(values) or pd.api.types.is_string_dtype(values):
                empty = values.astype("string").str.strip().fillna("") == ""
            else:
                empty = values.isna()
            assert not bool(empty.any()), column


def test_categorical_distributions_within_tolerance_of_source() -> None:
    sources = default_sources()
    store = generate_store(sources, make_settings())
    tolerance = 0.15

    def proportions(frame: pd.DataFrame, column: str) -> dict[str, float]:
        values = frame[column].astype("string").str.strip()
        counts = values[values != ""].value_counts()
        total = int(counts.sum())
        return {str(name): float(count) / total for name, count in counts.items()}

    for column in ("PaymentStatus", "PrimaryIssueType", "SupportChannel"):
        source = proportions(sources.churn, column)
        generated = proportions(store.customers, column)
        assert set(generated) == set(source)
        for name, share in source.items():
            assert generated[name] == pytest.approx(share, abs=tolerance), column

    source = proportions(sources.rafm, "Plan_Type")
    generated = proportions(store.transactions, "Plan_Type")
    assert set(generated) == set(source)
    for name, share in source.items():
        assert generated[name] == pytest.approx(share, abs=tolerance)


def test_empirical_fill_draws_from_source_classes() -> None:
    sources = default_sources()
    # The fixture plants empties; the source really carries them.
    assert int((sources.churn["PaymentStatus"].astype("string").str.strip() == "").sum()) > 0
    assert int(sources.churn["TotalBillAmount"].isna().sum()) > 0
    assert int((sources.rafm["Plan_Type"].astype("string").str.strip() == "").sum()) > 0

    store = generate_store(sources, make_settings())
    source_classes = set(sources.churn["PaymentStatus"].dropna())
    filled_rows = store.customers["PaymentStatus"].isin(source_classes)
    assert bool(filled_rows.all())
    plan_classes = set(sources.rafm["Plan_Type"].dropna())
    assert bool(store.transactions["Plan_Type"].isin(plan_classes).all())
    # Filled bills land inside the source's bill range.
    bill_min = float(sources.churn["TotalBillAmount"].min())
    bill_max = float(sources.churn["TotalBillAmount"].max())
    assert bool((store.customers["TotalBillAmount"] >= bill_min).all())
    assert bool((store.customers["TotalBillAmount"] <= bill_max).all())


def test_bound_violation_fails_loudly() -> None:
    sources = default_sources()
    tight = make_settings(datagen_max_tx_per_customer=5)
    with pytest.raises(ValidationError, match="DATAGEN_MAX_TX_PER_CUSTOMER"):
        generate_store(sources, tight)
