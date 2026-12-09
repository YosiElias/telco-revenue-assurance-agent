"""Join logic: the many-to-one customer assignment and the store assembly.

The customers table is the churn dataset's billing-cycle grain verbatim (all
cycle rows stay; the churn label and every trained-on column are untouched)
plus generator-assigned per-customer constants: latitude, longitude, region,
season, weather (from :mod:`datagen.geo`) and plan_type / dollar_weight.

The transactions table is the RAFM dataset verbatim plus the generator-added
``customer_id`` join key. The join is many-to-one with a bounded number of
transactions per customer (``DATAGEN_MAX_TX_PER_CUSTOMER``):

* each customer draws a plan type from the RAFM empirical plan distribution
  (customer counts allocated proportionally to the plan buckets' sizes);
* transactions are dealt only to customers of their own plan, so every
  transaction keeps its original ``Plan_Type`` value AND each customer's
  transactions agree on ``Plan_Type`` — constancy by construction, no
  rewrites. ``Plan_Type`` is the per-customer-constant RAFM column set (the
  user-deferred decision from the spec); the set lives in
  ``PER_CUSTOMER_CONSTANT_COLUMNS`` and is enforced after the join;
* per-bucket dealing is balanced (``base`` or ``base + 1`` transactions per
  customer), bounded by the configured maximum, and seeded.

Dollar weight is the mean of ``TotalBillAmount`` over all of a customer's
original billing-cycle rows, stored per customer; the per-cycle values stay
unchanged. Churn scoring stays query-side (latest ``BillingCycleStart``);
this module only reads that rule for the coupling signal.

Empty required fields are filled from the same empirical probability as the
rest of the column (draws from the column's non-empty values) before any
assembly, so the store never carries a NULL or empty required field.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np
import pandas as pd

from common.errors import ValidationError
from datagen.geo import GeoAssignment, assign_geography
from datagen.settings import DatagenSettings
from datagen.sources import EmpiricalClasses, SourceFrames, extract_empirical

#: Source (churn) columns -> store column names. Dataset-derived columns keep
#: their source-experiment names verbatim; the churn label column is the
#: source's ``HasChurned`` stored as the schema's ``Churn``.
CHURN_COLUMN_MAP: dict[str, str] = {
    "CustomerID": "CustomerID",
    "BillingCycleStart": "BillingCycleStart",
    "BillingCycleEnd": "BillingCycleEnd",
    "PaymentDueDate": "PaymentDueDate",
    "LastInteractionDate": "LastInteractionDate",
    "PaymentStatus": "PaymentStatus",
    "PrimaryIssueType": "PrimaryIssueType",
    "SupportChannel": "SupportChannel",
    "TotalBillAmount": "TotalBillAmount",
    "HasChurned": "Churn",
    "CallMinutes": "CallMinutes",
    "DataUsageGB": "DataUsageGB",
    "SMSCount": "SMSCount",
    "InternetSessions": "InternetSessions",
    "LateFee": "LateFee",
    "DiscountsApplied": "DiscountsApplied",
    "SupportInteractionCount": "SupportInteractionCount",
    "ResolutionTimeMinutes": "ResolutionTimeMinutes",
    "SatisfactionScore": "SatisfactionScore",
    "EscalationFlag": "EscalationFlag",
}
CHURN_DATE_COLUMNS: tuple[str, ...] = (
    "BillingCycleStart",
    "BillingCycleEnd",
    "PaymentDueDate",
    "LastInteractionDate",
)

#: Source (RAFM) columns -> store column names. The mapping is the identity:
#: every RAFM column keeps its source-experiment name verbatim (the schema's
#: naming rule; the fraud model's trained feature list uses the same names).
RAFM_COLUMN_MAP: dict[str, str] = {
    "Call_Duration": "Call_Duration",
    "Data_Usage": "Data_Usage",
    "Sms_Count": "Sms_Count",
    "Roaming_Indicator": "Roaming_Indicator",
    "MobileWallet_Use": "MobileWallet_Use",
    "Plan_Type": "Plan_Type",
    "Cost": "Cost",
    "Cellular_Location_Distance": "Cellular_Location_Distance",
    "Personal_Pin_Used": "Personal_Pin_Used",
    "Avg_Call_Duration": "Avg_Call_Duration",
    "Avg_Data_Usage": "Avg_Data_Usage",
    "Avg_Cost": "Avg_Cost",
    "Fraud": "Fraud",
}

#: The per-customer-constant RAFM column set (the spec's user-deferred
#: decision: ``Plan_Type`` at minimum). Enforced after the join — see
#: :func:`validate_store`.
PER_CUSTOMER_CONSTANT_COLUMNS: tuple[str, ...] = ("Plan_Type",)

#: Churn source columns that must never be empty and are filled from the
#: column's empirical distribution when they are. ``CustomerID`` is not
#: fillable: a cycle row without a customer id cannot be assigned, so it is
#: rejected loudly instead of silently merged into another customer.
CHURN_FILL_COLUMNS: tuple[str, ...] = (
    "BillingCycleStart",
    "BillingCycleEnd",
    "PaymentDueDate",
    "LastInteractionDate",
    "PaymentStatus",
    "PrimaryIssueType",
    "SupportChannel",
    "TotalBillAmount",
    "HasChurned",
    "CallMinutes",
    "DataUsageGB",
    "SMSCount",
    "InternetSessions",
    "LateFee",
    "DiscountsApplied",
    "SupportInteractionCount",
    "ResolutionTimeMinutes",
    "SatisfactionScore",
    "EscalationFlag",
)
RAFM_FILL_COLUMNS: tuple[str, ...] = tuple(RAFM_COLUMN_MAP)


@dataclass(frozen=True)
class GeneratedStore:
    """The fully generated analytical store, ready to load."""

    customers: pd.DataFrame
    transactions: pd.DataFrame
    #: The RNG-chosen poor-QoE region the churn coupling is planted into.
    outlier_region: str


def fill_required(
    frame: pd.DataFrame, columns: tuple[str, ...], rng: np.random.Generator
) -> pd.DataFrame:
    """Fill empty required values with draws from the column's empirical values.

    "Empty" is NaN/NA or a blank string. Each fill draws from the column's
    non-empty values, so the filled entries follow the same empirical
    probability as the rest of the column. The input frame is not mutated.
    """
    filled = frame.copy()
    for column in columns:
        values = filled[column]
        if pd.api.types.is_object_dtype(values) or pd.api.types.is_string_dtype(values):
            text = values.astype("string").str.strip().fillna("")
            missing = text == ""
        else:
            missing = values.isna()
        count = int(missing.sum())
        if count == 0:
            continue
        pool = values[~missing].to_numpy()
        if len(pool) == 0:
            message = f"column {column!r} is entirely empty; nothing to fill from"
            raise ValidationError(message)
        filled.loc[missing, column] = rng.choice(pool, size=count)
    return filled


def assign_transactions(
    rafm: pd.DataFrame,
    customer_ids: np.ndarray,
    empirical: EmpiricalClasses,
    settings: DatagenSettings,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """Assign plan types to customers and transactions to customers.

    Returns ``(customer_plan, tx_customer)``: the plan type per customer
    position (aligned with ``customer_ids``) and the owning customer id per
    RAFM row (aligned with the RAFM frame). Both are seeded and bounded by
    ``DATAGEN_MAX_TX_PER_CUSTOMER``; an unassignable configuration raises a
    ``ValidationError`` naming the bound, never silently drops transactions.
    """
    plans = list(empirical.plan_types)
    plan_of_tx = rafm["Plan_Type"].astype(str).to_numpy()
    n_tx = len(rafm)
    n_customers = len(customer_ids)
    maximum = settings.datagen_max_tx_per_customer
    if n_tx > n_customers * maximum:
        message = (
            f"{n_tx} transactions cannot be assigned to {n_customers} customers "
            f"within DATAGEN_MAX_TX_PER_CUSTOMER={maximum}; raise the bound"
        )
        raise ValidationError(message)

    # Per-plan customer counts, proportional to the plan buckets' transaction
    # shares (capacity-balanced); the last plan absorbs rounding.
    plan_counts: dict[str, int] = {}
    assigned = 0
    for plan in plans[:-1]:
        share = round(n_customers * int((plan_of_tx == plan).sum()) / n_tx)
        share = max(0, min(share, n_customers - assigned))
        plan_counts[plan] = share
        assigned += share
    plan_counts[plans[-1]] = n_customers - assigned

    permutation = rng.permutation(n_customers)
    customer_plan = np.empty(n_customers, dtype=object)
    cursor = 0
    for plan in plans:
        take = plan_counts[plan]
        customer_plan[permutation[cursor : cursor + take]] = plan
        cursor += take

    tx_customer = np.empty(n_tx, dtype=object)
    for plan in plans:
        tx_positions = np.flatnonzero(plan_of_tx == plan)
        if len(tx_positions) == 0:
            continue
        cust_positions = np.flatnonzero(customer_plan == plan)
        if len(cust_positions) == 0:
            message = (
                f"no customers were assigned plan {plan!r} but it has "
                f"{len(tx_positions)} transactions; the plan split is too skewed"
            )
            raise ValidationError(message)
        base, remainder = divmod(len(tx_positions), len(cust_positions))
        if base + (1 if remainder else 0) > maximum:
            message = (
                f"plan {plan!r} needs {len(tx_positions)} transactions over "
                f"{len(cust_positions)} customers, exceeding "
                f"DATAGEN_MAX_TX_PER_CUSTOMER={maximum}; raise the bound"
            )
            raise ValidationError(message)
        per_customer = np.full(len(cust_positions), base, dtype=int)
        if remainder:
            boosted = rng.permutation(len(cust_positions))[:remainder]
            per_customer[boosted] += 1
        shuffled = tx_positions[rng.permutation(len(tx_positions))]
        start = 0
        for position, count in enumerate(per_customer):
            rows = shuffled[start : start + count]
            tx_customer[rows] = customer_ids[cust_positions[position]]
            start += count
    return customer_plan, tx_customer


def _coerce_churn(values: pd.Series) -> pd.Series:
    """Coerce the source churn label to 0/1 integers, rejecting garbage."""
    if pd.api.types.is_bool_dtype(values):
        return values.astype(int)
    mapped = (
        values.astype("string")
        .str.strip()
        .str.lower()
        .map({"true": 1, "false": 0, "1": 1, "0": 0, "1.0": 1, "0.0": 0})
    )
    if mapped.isna().any():
        message = "HasChurned values must be boolean (true/false or 0/1)"
        raise ValidationError(message)
    return mapped.astype(int)


def _coerce_escalation(values: pd.Series) -> pd.Series:
    """Coerce the source EscalationFlag to 0/1 floats, rejecting garbage."""
    if pd.api.types.is_bool_dtype(values):
        return values.astype(int).astype(float)
    mapped = (
        values.astype("string")
        .str.strip()
        .str.lower()
        .map({"true": 1, "false": 0, "1": 1, "0": 0, "1.0": 1, "0.0": 0})
    )
    if mapped.isna().any():
        message = "EscalationFlag values must be boolean (true/false or 0/1)"
        raise ValidationError(message)
    return mapped.astype(int).astype(float)


def _parse_dates(frame: pd.DataFrame, columns: tuple[str, ...]) -> dict[str, pd.Series]:
    """Parse ISO date strings to ``datetime.date`` values, naming failures."""
    parsed: dict[str, pd.Series] = {}
    for column in columns:
        try:
            dates = pd.to_datetime(frame[column], format="ISO8601")
        except ValueError as error:
            message = f"churn column {column!r} carries unparseable dates: {error}"
            raise ValidationError(message) from error
        parsed[column] = dates.dt.date
    return parsed


def assemble_customers(
    churn: pd.DataFrame, geo: GeoAssignment, customer_plan: np.ndarray
) -> pd.DataFrame:
    """Build the customers table: cycle rows verbatim + per-customer constants."""
    customer_ids = churn["CustomerID"].astype(str)
    empty_ids = int(customer_ids.str.strip().eq("").sum())
    if empty_ids:
        message = f"{empty_ids} churn rows have an empty CustomerID; cannot assign them"
        raise ValidationError(message)

    bills = pd.to_numeric(churn["TotalBillAmount"]).astype(float)
    dollar_weight = bills.groupby(customer_ids, sort=True).mean()

    dates = _parse_dates(churn, CHURN_DATE_COLUMNS)
    frame = pd.DataFrame(
        {
            "CustomerID": customer_ids,
            "BillingCycleStart": dates["BillingCycleStart"],
            "BillingCycleEnd": dates["BillingCycleEnd"],
            "PaymentDueDate": dates["PaymentDueDate"],
            "LastInteractionDate": dates["LastInteractionDate"],
            "PaymentStatus": churn["PaymentStatus"].astype(str),
            "PrimaryIssueType": churn["PrimaryIssueType"].astype(str),
            "SupportChannel": churn["SupportChannel"].astype(str),
            "TotalBillAmount": bills,
            "Churn": _coerce_churn(churn["HasChurned"]).to_numpy(),
            # The churn model's remaining trained-on features, carried
            # verbatim from the source dataset (their source names).
            "CallMinutes": pd.to_numeric(churn["CallMinutes"]).astype(float),
            "DataUsageGB": pd.to_numeric(churn["DataUsageGB"]).astype(float),
            "SMSCount": pd.to_numeric(churn["SMSCount"]).astype(float),
            "InternetSessions": pd.to_numeric(churn["InternetSessions"]).astype(float),
            "LateFee": pd.to_numeric(churn["LateFee"]).astype(float),
            "DiscountsApplied": pd.to_numeric(churn["DiscountsApplied"]).astype(float),
            "SupportInteractionCount": pd.to_numeric(churn["SupportInteractionCount"]).astype(
                float
            ),
            "ResolutionTimeMinutes": pd.to_numeric(churn["ResolutionTimeMinutes"]).astype(float),
            "SatisfactionScore": pd.to_numeric(churn["SatisfactionScore"]).astype(float),
            "EscalationFlag": _coerce_escalation(churn["EscalationFlag"]).to_numpy(),
        }
    )
    per_customer = geo.customers.set_index("CustomerID")
    for column in ("latitude", "longitude", "region", "season", "weather"):
        frame[column] = customer_ids.map(per_customer[column])
    frame["plan_type"] = customer_ids.map(
        pd.Series(customer_plan, index=per_customer.index, dtype=object)
    )
    frame["dollar_weight"] = customer_ids.map(dollar_weight)
    return frame


def assemble_transactions(rafm: pd.DataFrame, tx_customer: np.ndarray) -> pd.DataFrame:
    """Build the transactions table: RAFM rows verbatim + the join key."""
    return pd.DataFrame(
        {
            "customer_id": tx_customer,
            "Call_Duration": pd.to_numeric(rafm["Call_Duration"]).astype(float),
            "Data_Usage": pd.to_numeric(rafm["Data_Usage"]).astype(float),
            "Sms_Count": pd.to_numeric(rafm["Sms_Count"]).astype(int),
            "Roaming_Indicator": pd.to_numeric(rafm["Roaming_Indicator"]).astype(int),
            "MobileWallet_Use": pd.to_numeric(rafm["MobileWallet_Use"]).astype(int),
            "Cost": pd.to_numeric(rafm["Cost"]).astype(float),
            "Personal_Pin_Used": pd.to_numeric(rafm["Personal_Pin_Used"]).astype(int),
            "Cellular_Location_Distance": pd.to_numeric(rafm["Cellular_Location_Distance"]).astype(
                float
            ),
            "Avg_Call_Duration": pd.to_numeric(rafm["Avg_Call_Duration"]).astype(float),
            "Avg_Data_Usage": pd.to_numeric(rafm["Avg_Data_Usage"]).astype(float),
            "Avg_Cost": pd.to_numeric(rafm["Avg_Cost"]).astype(float),
            "Plan_Type": rafm["Plan_Type"].astype(str),
            "Fraud": pd.to_numeric(rafm["Fraud"]).astype(int),
        }
    )


def generate_store(
    sources: SourceFrames,
    settings: DatagenSettings,
    *,
    rng: np.random.Generator | None = None,
) -> GeneratedStore:
    """Generate the analytical store from the three source frames.

    All sampling flows through one seeded generator (``numpy default_rng``),
    in a fixed operation order, so the same seed and the same source frames
    produce a byte-identical store across processes and PYTHONHASHSEED
    values.
    """
    resolved = rng if rng is not None else np.random.default_rng(settings.datagen_seed)

    churn = fill_required(sources.churn, CHURN_FILL_COLUMNS, resolved)
    rafm = fill_required(sources.rafm, RAFM_FILL_COLUMNS, resolved)
    empirical = extract_empirical(sources.starlink, rafm)

    geo = assign_geography(churn, empirical, settings, resolved)
    customer_ids = geo.customers["CustomerID"].to_numpy(dtype=object)
    customer_plan, tx_customer = assign_transactions(
        rafm, customer_ids, empirical, settings, resolved
    )

    customers = assemble_customers(churn, geo, customer_plan)
    transactions = assemble_transactions(rafm, tx_customer)
    store = GeneratedStore(
        customers=customers,
        transactions=transactions,
        outlier_region=geo.outlier_region,
    )
    validate_store(store)
    return store


def validate_store(store: GeneratedStore) -> None:
    """Enforce the store invariants the schema and spec pin.

    Runs after every generation (fail loudly instead of seeding a broken
    store): per-customer-constant columns are exactly single-valued per
    customer, ``customers.plan_type`` equals the transactions' constant, every
    transaction's customer exists, and no required field is empty.
    """
    grouped = store.transactions.groupby("customer_id", sort=True)
    for column in PER_CUSTOMER_CONSTANT_COLUMNS:
        distinct = grouped[column].nunique()
        if int(distinct.max()) > 1:
            offenders = distinct[distinct > 1]
            message = (
                f"transactions column {column!r} is not constant per customer for "
                f"{len(offenders)} customers (e.g. {offenders.index[0]!r})"
            )
            raise ValidationError(message)

    tx_plans = grouped["Plan_Type"].first()
    plan_mismatch = store.customers.assign(tx_plan=store.customers["CustomerID"].map(tx_plans))
    broken = plan_mismatch[
        plan_mismatch["tx_plan"].notna() & (plan_mismatch["plan_type"] != plan_mismatch["tx_plan"])
    ]
    if not broken.empty:
        message = (
            f"customers.plan_type disagrees with the transactions' Plan_Type for "
            f"{len(broken)} customers (e.g. {broken.iloc[0]['CustomerID']!r})"
        )
        raise ValidationError(message)

    known = set(store.customers["CustomerID"].astype(str))
    unknown = ~store.transactions["customer_id"].isin(known)
    if int(unknown.sum()) > 0:
        message = f"{int(unknown.sum())} transactions reference customers that do not exist"
        raise ValidationError(message)

    for name, frame in (
        ("customers", store.customers),
        ("transactions", store.transactions),
    ):
        for column in frame.columns:
            values = frame[column]
            if pd.api.types.is_object_dtype(values) or pd.api.types.is_string_dtype(values):
                empty = values.astype("string").str.strip().fillna("") == ""
            else:
                empty = values.isna()
            if bool(empty.any()):
                message = f"{name} column {column!r} carries empty required values"
                raise ValidationError(message)


def store_digest(store: GeneratedStore) -> str:
    """Return a stable digest of the generated store (determinism checks).

    SHA-256 over each table's canonical CSV serialization — column order,
    row order and float formatting are all deterministic functions of the
    generation inputs, so identical inputs give identical digests and any
    difference in output changes the digest.
    """
    digest = hashlib.sha256()
    for name, frame in (
        ("customers", store.customers),
        ("transactions", store.transactions),
    ):
        digest.update(name.encode("utf-8"))
        digest.update(frame.to_csv(index=False).encode("utf-8"))
    return digest.hexdigest()
