from __future__ import annotations

from telco_prediction.cache import PredictionCache, stable_cache_key


def test_stable_cache_key_ignores_field_order_and_rejects_nan() -> None:
    first = stable_cache_key({"model": "m", "features": [1.0, 2.0]})
    second = stable_cache_key({"features": [1.0, 2.0], "model": "m"})

    assert first == second
    try:
        stable_cache_key({"value": float("nan")})
    except ValueError as error:
        assert "Out of range float values" in str(error)
    else:
        raise AssertionError("NaN cache identities must be rejected")


def test_cache_expires_entries_and_counts_observability() -> None:
    now = 100.0
    cache = PredictionCache[str](ttl_seconds=10.0, clock=lambda: now)

    cache.set("key", "value")
    assert cache.get("key") == "value"
    now = 111.0
    assert cache.get("key") is None
    assert (cache.hits, cache.misses, cache.size) == (1, 1, 0)


def test_cache_is_bounded_and_evicts_oldest_entry() -> None:
    cache = PredictionCache[int](max_entries=2)
    cache.set("first", 1)
    cache.set("second", 2)
    cache.set("third", 3)

    assert cache.size == 2
    assert cache.get("first") is None
    assert cache.get("second") == 2
    assert cache.get("third") == 3
