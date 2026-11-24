from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from statistics import fmean

from telco_data_store.sources import RawSourceRow, SourceRecord, field_value

CHURN_CUSTOMER_FIELDS = ("customer_id", "customerid")
CHURN_PLAN_FIELDS = ("plan_type", "plantype", "plan")
RAFM_PLAN_FIELDS = ("plan_type", "plantype", "plan")


@dataclass(frozen=True)
class BillingRecord:
    source_row_number: int
    customer_id: str
    billing_cycle_start: datetime
    total_bill_amount: Decimal
    has_churned: bool
    source_payload: dict[str, str]


@dataclass(frozen=True)
class QoeRecord:
    source_row_number: int
    latitude: float
    longitude: float
    qoe_score: float
    season: str
    weather: str
    source_payload: dict[str, str]


@dataclass(frozen=True)
class CustomerRecord:
    customer_id: str
    dollar_weight: Decimal
    latitude: float
    longitude: float
    region: str
    season: str
    weather: str
    plan_type: str
    latest_billing_cycle_start: datetime
    latest_total_bill_amount: Decimal
    latest_has_churned: bool
    source_payload: dict[str, str]


@dataclass(frozen=True)
class TransactionRecord:
    transaction_id: str
    source_row_number: int
    customer_id: str
    call_duration: float
    data_usage: float
    sms_count: int
    roaming_indicator: bool
    mobile_wallet_use: bool
    plan_type: str
    cost: float
    cellular_location_distance: float
    personal_pin_used: bool
    avg_call_duration: float
    avg_data_usage: float
    avg_cost: float
    fraud: bool
    source_payload: dict[str, str]


class SeedGenerationError(RuntimeError):
    pass


def parse_datetime(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise SeedGenerationError(f"invalid datetime value: {value!r}") from error


def parse_bool(value: str) -> bool:
    normalized = value.strip().casefold()
    if normalized in {"true", "1", "yes", "y"}:
        return True
    if normalized in {"false", "0", "no", "n"}:
        return False
    raise SeedGenerationError(f"invalid boolean value: {value!r}")


def parse_float(value: str, field_name: str) -> float:
    try:
        return float(value)
    except ValueError as error:
        raise SeedGenerationError(f"invalid numeric value for {field_name}: {value!r}") from error


def parse_int(value: str, field_name: str) -> int:
    try:
        return int(float(value))
    except ValueError as error:
        raise SeedGenerationError(f"invalid integer value for {field_name}: {value!r}") from error


def empirical_value(
    values: Iterable[str | None], field_name: str, random_state: random.Random
) -> str:
    observed = [value for value in values if value is not None and value.strip() != ""]
    if not observed:
        raise SeedGenerationError(f"cannot repair required field {field_name}: no observed values")
    return random_state.choice(observed)


def _churn_repaired_rows(
    rows: Sequence[RawSourceRow], random_state: random.Random
) -> Iterator[tuple[SourceRecord, str, datetime, Decimal, bool, str]]:
    customer_ids = [field_value(row.data, *CHURN_CUSTOMER_FIELDS) for row in rows]
    cycle_starts = [
        field_value(row.data, "billing_cycle_start", "billingcyclestart") for row in rows
    ]
    bill_amounts = [field_value(row.data, "total_bill_amount", "totalbillamount") for row in rows]
    churn_values = [field_value(row.data, "has_churned", "haschurned", "churn") for row in rows]
    plan_types = [field_value(row.data, *CHURN_PLAN_FIELDS) for row in rows]
    for index, row in enumerate(rows):
        record = SourceRecord(row)
        customer_id = customer_ids[index] or empirical_value(
            customer_ids, "customer_id", random_state
        )
        cycle_start = cycle_starts[index] or empirical_value(
            cycle_starts, "billing_cycle_start", random_state
        )
        bill_amount = bill_amounts[index] or empirical_value(
            bill_amounts, "total_bill_amount", random_state
        )
        has_churned = churn_values[index] or empirical_value(
            churn_values, "has_churned", random_state
        )
        plan_type = plan_types[index] or empirical_value(plan_types, "plan_type", random_state)
        yield (
            record,
            customer_id,
            parse_datetime(cycle_start),
            Decimal(bill_amount),
            parse_bool(has_churned),
            plan_type,
        )


def _qoe_repaired_rows(
    rows: Sequence[RawSourceRow], random_state: random.Random
) -> Iterator[QoeRecord]:
    latitudes = [field_value(row.data, "latitude", "lat") for row in rows]
    longitudes = [field_value(row.data, "longitude", "lon", "lng") for row in rows]
    scores = [field_value(row.data, "qoe_score", "qoescore", "score") for row in rows]
    seasons = [field_value(row.data, "season") for row in rows]
    weathers = [field_value(row.data, "weather", "weather_condition") for row in rows]
    for index, row in enumerate(rows):
        latitude = latitudes[index] or empirical_value(latitudes, "latitude", random_state)
        longitude = longitudes[index] or empirical_value(longitudes, "longitude", random_state)
        score = scores[index] or empirical_value(scores, "qoe_score", random_state)
        season = seasons[index] or empirical_value(seasons, "season", random_state)
        weather = weathers[index] or empirical_value(weathers, "weather", random_state)
        yield QoeRecord(
            source_row_number=row.row_number,
            latitude=parse_float(latitude, "latitude"),
            longitude=parse_float(longitude, "longitude"),
            qoe_score=parse_float(score, "qoe_score"),
            season=season,
            weather=weather,
            source_payload=row.data,
        )


def _rafm_observed(rows: Iterable[RawSourceRow]) -> dict[str, list[str | None]]:
    required = {
        "call_duration": ("call_duration", "callduration"),
        "data_usage": ("data_usage", "datausage"),
        "sms_count": ("sms_count", "smscount"),
        "roaming_indicator": ("roaming_indicator", "roamingindicator"),
        "mobile_wallet_use": ("mobile_wallet_use", "mobilewalletuse"),
        "plan_type": RAFM_PLAN_FIELDS,
        "cost": ("cost",),
        "cellular_location_distance": ("cellular_location_distance", "cellularlocationdistance"),
        "personal_pin_used": ("personal_pin_used", "personalpinused"),
        "avg_call_duration": ("avg_call_duration", "average_call_duration", "avgcallduration"),
        "avg_data_usage": ("avg_data_usage", "average_data_usage", "avgdatausage"),
        "avg_cost": ("avg_cost", "average_cost", "avgcost"),
        "fraud": ("fraud",),
    }
    return {
        field: [field_value(row.data, *aliases) for row in rows]
        for field, aliases in required.items()
    }


def _rafm_repaired_rows(
    rows: Iterable[RawSourceRow],
    observed: dict[str, list[str | None]],
    random_state: random.Random,
) -> Iterator[dict[str, object]]:
    required = {
        "call_duration": ("call_duration", "callduration"),
        "data_usage": ("data_usage", "datausage"),
        "sms_count": ("sms_count", "smscount"),
        "roaming_indicator": ("roaming_indicator", "roamingindicator"),
        "mobile_wallet_use": ("mobile_wallet_use", "mobilewalletuse"),
        "plan_type": RAFM_PLAN_FIELDS,
        "cost": ("cost",),
        "cellular_location_distance": ("cellular_location_distance", "cellularlocationdistance"),
        "personal_pin_used": ("personal_pin_used", "personalpinused"),
        "avg_call_duration": ("avg_call_duration", "average_call_duration", "avgcallduration"),
        "avg_data_usage": ("avg_data_usage", "average_data_usage", "avgdatausage"),
        "avg_cost": ("avg_cost", "average_cost", "avgcost"),
        "fraud": ("fraud",),
    }
    for row in rows:
        values: dict[str, object] = {
            field: field_value(row.data, *aliases)
            or empirical_value(observed[field], field, random_state)
            for field, aliases in required.items()
        }
        values["source_row_number"] = row.row_number
        values["source_payload"] = row.data
        yield values


def _region_for(latitude: float, longitude: float) -> str:
    return f"{math.floor(latitude / 10) * 10}:{math.floor(longitude / 10) * 10}"


def _choose_empirical(
    values: Sequence[str], random_state: random.Random, fallback: Sequence[str], field_name: str
) -> str:
    pool = values if values else fallback
    if not pool:
        raise SeedGenerationError(f"cannot generate {field_name}: no observed classes")
    counts = Counter(pool)
    choices = list(counts)
    weights = [counts[value] for value in choices]
    return random_state.choices(choices, weights=weights, k=1)[0]


def _assign_customers(
    billing_records: Sequence[BillingRecord],
    latest_by_customer: dict[str, BillingRecord],
    qoe_records: Sequence[QoeRecord],
    coupling: float,
    random_state: random.Random,
) -> tuple[dict[str, QoeRecord], dict[str, tuple[str, str]]]:
    if not qoe_records:
        raise SeedGenerationError("QoE source is empty")
    customer_ids = list(dict.fromkeys(record.customer_id for record in billing_records))
    if len(customer_ids) > len(qoe_records):
        raise SeedGenerationError(
            "QoE source has too few rows for coordinate sampling without replacement"
        )
    by_region: dict[str, list[QoeRecord]] = defaultdict(list)
    for record in qoe_records:
        by_region[_region_for(record.latitude, record.longitude)].append(record)
    poor_region = min(
        by_region,
        key=lambda region: fmean(record.qoe_score for record in by_region[region]),
    )
    other_regions = [region for region in by_region if region != poor_region]
    global_seasons = [record.season for record in qoe_records]
    global_weathers = [record.weather for record in qoe_records]
    region_weather: dict[str, tuple[str, str]] = {}
    for region, records in by_region.items():
        region_weather[region] = (
            _choose_empirical(
                [record.season for record in records], random_state, global_seasons, "season"
            ),
            _choose_empirical(
                [record.weather for record in records], random_state, global_weathers, "weather"
            ),
        )
    remaining = {region: list(records) for region, records in by_region.items()}
    assignments: dict[str, QoeRecord] = {}
    for customer_id in customer_ids:
        if coupling > 0 and random_state.random() < coupling:
            preferred = (
                [poor_region] if latest_by_customer[customer_id].has_churned else other_regions
            )
        else:
            preferred = list(remaining)
        available = [region for region in preferred if remaining[region]]
        if not available:
            available = [region for region in remaining if remaining[region]]
        if not available:
            raise SeedGenerationError("coordinate sampling exhausted available locations")
        region = random_state.choice(available)
        pool = remaining[region]
        assignments[customer_id] = pool.pop(random_state.randrange(len(pool)))
    return assignments, region_weather


def generate_customers(
    churn_rows: Iterable[RawSourceRow],
    qoe_rows: Iterable[RawSourceRow],
    random_seed: int = 42,
    qoe_churn_coupling: float = 0.75,
) -> tuple[list[CustomerRecord], list[BillingRecord], list[QoeRecord]]:
    random_state = random.Random(random_seed)
    churn_row_list = list(churn_rows)
    qoe_row_list = list(qoe_rows)
    billing_records: list[BillingRecord] = []
    plan_types: dict[str, str] = {}
    for record, customer_id, cycle_start, amount, churned, plan_type in _churn_repaired_rows(
        churn_row_list, random_state
    ):
        billing_records.append(
            BillingRecord(
                source_row_number=record.row.row_number,
                customer_id=customer_id,
                billing_cycle_start=cycle_start,
                total_bill_amount=amount,
                has_churned=churned,
                source_payload=record.row.data,
            )
        )
        plan_types.setdefault(customer_id, plan_type)
    if not billing_records:
        raise SeedGenerationError("churn source is empty")
    qoe_records = list(_qoe_repaired_rows(qoe_row_list, random_state))
    grouped_billing: dict[str, list[BillingRecord]] = defaultdict(list)
    for record in billing_records:
        grouped_billing[record.customer_id].append(record)
    latest_by_customer = {
        customer_id: max(
            records, key=lambda record: (record.billing_cycle_start, record.source_row_number)
        )
        for customer_id, records in grouped_billing.items()
    }
    assignments, region_weather = _assign_customers(
        billing_records, latest_by_customer, qoe_records, qoe_churn_coupling, random_state
    )
    customers: list[CustomerRecord] = []
    for customer_id in dict.fromkeys(record.customer_id for record in billing_records):
        cycles = grouped_billing[customer_id]
        latest = latest_by_customer[customer_id]
        location = assignments[customer_id]
        region = _region_for(location.latitude, location.longitude)
        season, weather = region_weather[region]
        customers.append(
            CustomerRecord(
                customer_id=customer_id,
                dollar_weight=Decimal(
                    str(round(fmean(float(cycle.total_bill_amount) for cycle in cycles), 2))
                ),
                latitude=location.latitude,
                longitude=location.longitude,
                region=region,
                season=season,
                weather=weather,
                plan_type=plan_types[customer_id],
                latest_billing_cycle_start=latest.billing_cycle_start,
                latest_total_bill_amount=latest.total_bill_amount,
                latest_has_churned=latest.has_churned,
                source_payload=latest.source_payload,
            )
        )
    return customers, billing_records, qoe_records


def iter_transactions(
    rafm_rows: Iterable[RawSourceRow],
    customers: Sequence[CustomerRecord],
    random_seed: int = 42,
) -> Iterator[TransactionRecord]:
    random_state = random.Random(random_seed)
    row_list = list(rafm_rows)
    observed = _rafm_observed(row_list)
    yield from _iter_repaired_transactions(row_list, observed, random_state, customers)


def _iter_repaired_transactions(
    rows: Iterable[RawSourceRow],
    observed: dict[str, list[str | None]],
    random_state: random.Random,
    customers: Sequence[CustomerRecord],
) -> Iterator[TransactionRecord]:
    pools: dict[str, list[str]] = defaultdict(list)
    for customer in customers:
        pools[customer.plan_type.casefold()].append(customer.customer_id)
    for pool in pools.values():
        random_state.shuffle(pool)
    cursors: dict[str, int] = defaultdict(int)
    for values in _rafm_repaired_rows(rows, observed, random_state):
        plan_type = str(values["plan_type"])
        pool_key = plan_type.casefold()
        pool = pools.get(pool_key)
        if not pool:
            raise SeedGenerationError(
                f"no customers match RAFM Plan_Type {plan_type!r}; "
                "cannot preserve per-customer consistency"
            )
        customer_id = pool[cursors[pool_key] % len(pool)]
        cursors[pool_key] += 1
        source_row_number = int(values["source_row_number"])
        yield TransactionRecord(
            transaction_id=f"rafm-{source_row_number:09d}",
            source_row_number=source_row_number,
            customer_id=customer_id,
            call_duration=parse_float(str(values["call_duration"]), "call_duration"),
            data_usage=parse_float(str(values["data_usage"]), "data_usage"),
            sms_count=parse_int(str(values["sms_count"]), "sms_count"),
            roaming_indicator=parse_bool(str(values["roaming_indicator"])),
            mobile_wallet_use=parse_bool(str(values["mobile_wallet_use"])),
            plan_type=plan_type,
            cost=parse_float(str(values["cost"]), "cost"),
            cellular_location_distance=parse_float(
                str(values["cellular_location_distance"]), "cellular_location_distance"
            ),
            personal_pin_used=parse_bool(str(values["personal_pin_used"])),
            avg_call_duration=parse_float(str(values["avg_call_duration"]), "avg_call_duration"),
            avg_data_usage=parse_float(str(values["avg_data_usage"]), "avg_data_usage"),
            avg_cost=parse_float(str(values["avg_cost"]), "avg_cost"),
            fraud=parse_bool(str(values["fraud"])),
            source_payload=dict(values["source_payload"]),
        )


def iter_transactions_from_factory(
    row_factory: Callable[[], Iterable[RawSourceRow]],
    customers: Sequence[CustomerRecord],
    random_seed: int = 42,
) -> Iterator[TransactionRecord]:
    random_state = random.Random(random_seed)
    observed = _rafm_observed(row_factory())
    yield from _iter_repaired_transactions(row_factory(), observed, random_state, customers)
