"""predict_churn: the churn tool over the KServe V2 churn endpoint.

One private transport path per the pinned approach: cache check -> fetch
features via data-api -> Telco-AIX preprocessing -> V2 request -> endpoint ->
parse -> cache store. The tool signature and result model stay frozen domain
I/O; swapping the serving backend changes only this module's internals,
never a signature or agent code.
"""

from __future__ import annotations

from collections.abc import Sequence

from common.errors import UpstreamDependency
from data import ChurnFeaturesRecord
from predictions.models import MAX_BATCH_SIZE, ChurnLabel, ChurnPrediction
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
CHURN_MODEL_ROUTE = "churn-lgbm"

#: The serving artifact's features.json column order (the reindex target):
#: the churn experiment's full trained-on feature set — 11 numerics carried
#: verbatim from the store's latest-cycle row plus the 3 ordinal-mapped
#: categoricals.
CHURN_FEATURE_NAMES: tuple[str, ...] = (
    "CallMinutes",
    "DataUsageGB",
    "SMSCount",
    "InternetSessions",
    "TotalBillAmount",
    "PaymentStatus",
    "LateFee",
    "DiscountsApplied",
    "SupportInteractionCount",
    "PrimaryIssueType",
    "ResolutionTimeMinutes",
    "SatisfactionScore",
    "EscalationFlag",
    "SupportChannel",
)

#: Ordinal maps carried verbatim from the Telco-AIX churn experiment.
PAYMENT_STATUS_ORDINAL: dict[str, float] = {"Paid": 0.0, "Partial": 0.5, "Unpaid": 1.0}
PRIMARY_ISSUE_TYPE_ORDINAL: dict[str, float] = {
    "": 0.0,
    "Billing": 0.7,
    "Technical": 0.8,
    "Service Quality": 0.6,
}
SUPPORT_CHANNEL_ORDINAL: dict[str, float] = {
    "": 0.0,
    "Phone": 1.0,
    "Chat": 0.5,
    "Email": 0.2,
}


def build_churn_row(record: ChurnFeaturesRecord, feature_names: Sequence[str]) -> list[float]:
    """One request row: ordinal maps, ID/date drops, reindex with fill 0.

    The row's column set and order follow ``feature_names`` (the artifact's
    features.json) exactly: CustomerID and the date columns are dropped, the
    11 numeric features flow verbatim from the record, the ordinal-mapped
    columns are present, and any feature name the record does not carry
    fills 0. Unmapped categorical values (impossible under the generator's
    vocabulary) also fill 0.
    """
    values: dict[str, float] = {
        "CallMinutes": record.CallMinutes,
        "DataUsageGB": record.DataUsageGB,
        "SMSCount": record.SMSCount,
        "InternetSessions": record.InternetSessions,
        "TotalBillAmount": record.TotalBillAmount,
        "PaymentStatus": PAYMENT_STATUS_ORDINAL.get(record.PaymentStatus, 0.0),
        "LateFee": record.LateFee,
        "DiscountsApplied": record.DiscountsApplied,
        "SupportInteractionCount": record.SupportInteractionCount,
        "PrimaryIssueType": PRIMARY_ISSUE_TYPE_ORDINAL.get(record.PrimaryIssueType, 0.0),
        "ResolutionTimeMinutes": record.ResolutionTimeMinutes,
        "SatisfactionScore": record.SatisfactionScore,
        "EscalationFlag": record.EscalationFlag,
        "SupportChannel": SUPPORT_CHANNEL_ORDINAL.get(record.SupportChannel, 0.0),
    }
    return [values.get(name, 0.0) for name in feature_names]


async def predict_churn(customer_ids: list[str]) -> list[ChurnPrediction]:
    """Per-customer churn prediction on the latest billing cycle.

    Input: customer IDs. Output: position-aligned with the input list; one
    ChurnPrediction per input customer id, in input order; unknown customers
    occupy in-place error slots. Inputs are chunked at MAX_BATCH_SIZE.
    """
    runtime = current_runtime()
    results: list[ChurnPrediction] = []
    for start in range(0, len(customer_ids), MAX_BATCH_SIZE):
        chunk = customer_ids[start : start + MAX_BATCH_SIZE]
        results.extend(await _predict_churn_chunk(runtime, chunk))
    return results


async def _predict_churn_chunk(
    runtime: PredictionRuntime, customer_ids: list[str]
) -> list[ChurnPrediction]:
    unique_ids, positions = plan_unique_inputs(customer_ids)
    slots: list[ChurnPrediction | None] = [None] * len(customer_ids)
    version = runtime.settings.model_serving_version
    misses = serve_cached(
        runtime.cache,
        tool_name="predict_churn",
        version=version,
        unique_ids=unique_ids,
        positions=positions,
        slots=slots,
        result_type=ChurnPrediction,
    )
    if misses:
        rows = await fetch_via_data_service(lambda service: service.fetch_churn_features(misses))
        rows_by_id = {row.CustomerID: row for row in rows}
        pending: list[tuple[str, list[float]]] = []
        for customer_id in misses:
            record = rows_by_id.get(customer_id)
            if record is None:
                fill_slots(slots, positions, customer_id, _unknown_customer(customer_id))
                continue
            pending.append((customer_id, build_churn_row(record, CHURN_FEATURE_NAMES)))
        if pending:
            probabilities = await post_v2_infer(
                runtime.clients.churn,
                base_url=runtime.settings.churn_inference_url,
                model_route=CHURN_MODEL_ROUTE,
                rows=[row for _, row in pending],
                dependency=UpstreamDependency.CHURN_MODEL,
                description="churn",
            )
            for (customer_id, _), probability in zip(pending, probabilities, strict=True):
                prediction = _churn_result(customer_id, probability)
                runtime.cache.put("predict_churn", customer_id, version, prediction)
                fill_slots(slots, positions, customer_id, prediction)
    return finalize_slots(slots)


def _churn_result(customer_id: str, churn_probability: float) -> ChurnPrediction:
    label: ChurnLabel = "Will Churn" if churn_probability >= 0.5 else "Will Not Churn"
    return ChurnPrediction(
        customer_id=customer_id,
        status="ok",
        label=label,
        churn_probability=churn_probability,
        error=None,
    )


def _unknown_customer(customer_id: str) -> ChurnPrediction:
    return ChurnPrediction(
        customer_id=customer_id,
        status="error",
        label=None,
        churn_probability=None,
        error=f"unknown customer id {customer_id!r}",
    )
