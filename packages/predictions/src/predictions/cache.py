"""The in-process prediction cache: TTL plus a bound, LRU eviction.

Keyed by ``(tool name, canonical serialization of the single-item input,
MODEL_SERVING_VERSION)`` per ``contracts/prediction-tools-api.md`` §5, so a
warm hit performs zero data-fetch and zero model-endpoint calls, results
never cross-contaminate between tools, and a serving-version bump (a retrain)
invalidates every prior entry. Reads are non-destructive: a hit leaves the
entry retrievable. The cache is in-process state for the process lifetime
and invisible to callers — no cache type, key, or invalidation hook appears
in any tool signature.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta

from common.clock import Clock, SystemClock
from predictions.models import ChurnPrediction, FraudPrediction, QoePrediction

#: Every tool's result type — the cache stores the domain object itself.
PredictionResult = ChurnPrediction | FraudPrediction | QoePrediction

#: (tool name, canonical input, model serving version).
CacheKey = tuple[str, str, str]


def canonical_input(item: str | int) -> str:
    """Deterministic serialization of one single-item tool input."""
    return json.dumps(item, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class _CacheEntry:
    result: PredictionResult
    expires_at: datetime


class PredictionCache:
    """In-process memoization with TTL, a bound, and LRU eviction."""

    def __init__(
        self, *, ttl_seconds: float, max_entries: int, clock: Clock = SystemClock()
    ) -> None:
        """Bind the TTL, the entry bound, and the time source (mockable)."""
        self._ttl = timedelta(seconds=ttl_seconds)
        self._max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[CacheKey, _CacheEntry] = OrderedDict()

    def get(
        self, tool_name: str, item: str | int, model_serving_version: str
    ) -> PredictionResult | None:
        """Non-destructive read: the entry, or None on miss/expiry/eviction."""
        key = (tool_name, canonical_input(item), model_serving_version)
        entry = self._entries.get(key)
        if entry is None:
            return None
        if self._clock.now() >= entry.expires_at:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return entry.result

    def get_as[T: PredictionResult](
        self,
        tool_name: str,
        item: str | int,
        model_serving_version: str,
        result_type: type[T],
    ) -> T | None:
        """Typed read: the entry when it is a ``result_type``, else None."""
        value = self.get(tool_name, item, model_serving_version)
        return value if isinstance(value, result_type) else None

    def put(
        self,
        tool_name: str,
        item: str | int,
        model_serving_version: str,
        result: PredictionResult,
    ) -> None:
        """Store under the key; evict least-recently-used beyond the bound."""
        key = (tool_name, canonical_input(item), model_serving_version)
        self._entries[key] = _CacheEntry(result=result, expires_at=self._clock.now() + self._ttl)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
