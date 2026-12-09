"""predict_fraud: the fraud tool over the KServe V2 fraud endpoint.

One private transport path per the pinned approach: cache check -> fetch
transaction rows via data-api -> get_dummies(Plan_Type, drop_first) +
reindex to features.json -> V2 request -> endpoint -> parse -> cache store.
The bare estimator scores positionally, so the reindex to the published
column order is mandatory before sending — a permuted row silently
mispredicts instead of erroring.
"""

from __future__ import annotations

from collections.abc import Sequence

from common.errors import UpstreamDependency
from data import TransactionRecord
from predictions.models import MAX_BATCH_SIZE, FraudLabel, FraudPrediction
from predictions.runtime import (
    PredictionRuntime,
    current_runtime,
    fetch_via_data_service,
    fill_slots,
    finalize_slots,
    plan_unique_inputs,
    serve_cached,
)
from predictions.v2 import post_v2_infer

#: The V2 route segment (equals the InferenceService name).
FRAUD_MODEL_ROUTE = "fraud-rf"

#: The serving artifact's features.json column order (the reindex target):
#: the post-get_dummies column list from the Telco-AIX RAFM experiment. The
#: store carries the same source-experiment names, so the record's fields
#: map 1:1 onto the feature list; the only derived column is the
#: ``Plan_Type_prepaid`` dummy (the store's plan vocabulary is
#: {postpaid, prepaid} and the experiment's get_dummies(drop_first=True)
#: keeps exactly the prepaid indicator).
FRAUD_FEATURE_NAMES: tuple[str, ...] = (
    "Call_Duration",
    "Data_Usage",
    "Sms_Count",
    "Roaming_Indicator",
    "MobileWallet_Use",
    "Cost",
    "Cellular_Location_Distance",
    "Personal_Pin_Used",
    "Avg_Call_Duration",
    "Avg_Data_Usage",
    "Avg_Cost",
    "Plan_Type_prepaid",
)

_PLAN_TYPE_PREFIX = "Plan_Type_"


def build_fraud_row(record: TransactionRecord, feature_names: Sequence[str]) -> list[float]:
    """One request row: get_dummies(Plan_Type, drop_first) + positional reindex.

    Equivalent to the experiment's ``get_dummies(columns=["Plan_Type"],
    drop_first=True)`` followed by a reindex to ``feature_names`` with fill 0:
    a row of category X (other than the dropped first) carries 1 in the
    ``Plan_Type_X`` column and 0 elsewhere — including the dropped-first
    category and unseen categories, which the reindex fills with 0.
    """
    plan_type = record.Plan_Type or ""
    values: dict[str, float] = {
        "Call_Duration": _number(record.Call_Duration),
        "Data_Usage": _number(record.Data_Usage),
        "Sms_Count": _number(record.Sms_Count),
        "Roaming_Indicator": _number(record.Roaming_Indicator),
        "MobileWallet_Use": _number(record.MobileWallet_Use),
        "Cost": _number(record.Cost),
        "Personal_Pin_Used": _number(record.Personal_Pin_Used),
        "Cellular_Location_Distance": _number(record.Cellular_Location_Distance),
        "Avg_Call_Duration": _number(record.Avg_Call_Duration),
        "Avg_Data_Usage": _number(record.Avg_Data_Usage),
        "Avg_Cost": _number(record.Avg_Cost),
    }
    row: list[float] = []
    for name in feature_names:
        if name.startswith(_PLAN_TYPE_PREFIX):
            row.append(1.0 if plan_type == name.removeprefix(_PLAN_TYPE_PREFIX) else 0.0)
        else:
            row.append(values.get(name, 0.0))
    return row


async def predict_fraud(transaction_ids: list[int]) -> list[FraudPrediction]:
    """Per-transaction fraud prediction.

    Input: transaction ids (the transactions table's BIGINT identity, as
    returned by data-api). Output: position-aligned with the input list; one
    FraudPrediction per input transaction id, in input order; unknown
    transaction ids occupy in-place error slots. Inputs are chunked at
    MAX_BATCH_SIZE.
    """
    runtime = current_runtime()
    results: list[FraudPrediction] = []
    for start in range(0, len(transaction_ids), MAX_BATCH_SIZE):
        chunk = transaction_ids[start : start + MAX_BATCH_SIZE]
        results.extend(await _predict_fraud_chunk(runtime, chunk))
    return results


async def _predict_fraud_chunk(
    runtime: PredictionRuntime, transaction_ids: list[int]
) -> list[FraudPrediction]:
    unique_ids, positions = plan_unique_inputs(transaction_ids)
    slots: list[FraudPrediction | None] = [None] * len(transaction_ids)
    version = runtime.settings.model_serving_version
    misses = serve_cached(
        runtime.cache,
        tool_name="predict_fraud",
        version=version,
        unique_ids=unique_ids,
        positions=positions,
        slots=slots,
        result_type=FraudPrediction,
    )
    if misses:
        rows = await fetch_via_data_service(lambda service: service.fetch_transactions(misses))
        rows_by_id = {row.id: row for row in rows if row.id is not None}
        pending: list[tuple[int, TransactionRecord]] = []
        for transaction_id in misses:
            record = rows_by_id.get(transaction_id)
            if record is None:
                fill_slots(slots, positions, transaction_id, _unknown_transaction(transaction_id))
                continue
            pending.append((transaction_id, record))
        if pending:
            probabilities = await post_v2_infer(
                runtime.clients.fraud,
                base_url=runtime.settings.fraud_inference_url,
                model_route=FRAUD_MODEL_ROUTE,
                rows=[build_fraud_row(record, FRAUD_FEATURE_NAMES) for _, record in pending],
                dependency=UpstreamDependency.FRAUD_MODEL,
                description="fraud",
            )
            for (transaction_id, record), probability in zip(pending, probabilities, strict=True):
                prediction = _fraud_result(transaction_id, record, probability)
                runtime.cache.put("predict_fraud", transaction_id, version, prediction)
                fill_slots(slots, positions, transaction_id, prediction)
    return finalize_slots(slots)


def _fraud_result(
    transaction_id: int, record: TransactionRecord, fraud_probability: float
) -> FraudPrediction:
    label: FraudLabel = "Fraud" if fraud_probability >= 0.5 else "Non-Fraud"
    return FraudPrediction(
        transaction_id=transaction_id,
        customer_id=record.customer_id or "",
        status="ok",
        label=label,
        fraud_probability=fraud_probability,
        error=None,
    )


def _unknown_transaction(transaction_id: int) -> FraudPrediction:
    return FraudPrediction(
        transaction_id=transaction_id,
        customer_id="",
        status="error",
        label=None,
        fraud_probability=None,
        error=f"unknown transaction id {transaction_id}",
    )


def _number(value: float | None) -> float:
    """Read a projected-out numeric field as the reindex fill value."""
    return 0.0 if value is None else value
