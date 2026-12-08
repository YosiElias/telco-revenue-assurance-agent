"""Determinism: same seed -> identical store across processes, new seed -> new store.

datagen-ac-1. The subprocess cases re-run generation in fresh interpreters
with different ``PYTHONHASHSEED`` values (hash randomization cannot be
changed inside a running process), so the identical digests prove the output
is a pure function of (seed, source frames) with no dependence on process
hash state.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from _sources import default_sources, make_settings

from datagen import generate_store, store_digest

TESTS_DIR = Path(__file__).resolve().parent

_SUBPROCESS_CODE = """
import sys
import _sources
from datagen import generate_store, store_digest

settings = _sources.make_settings(datagen_seed=int(sys.argv[1]))
print(store_digest(generate_store(_sources.default_sources(), settings)))
"""


def _digest_in_subprocess(seed: int, pythonhashseed: str) -> str:
    environment = {
        **os.environ,
        "PYTHONHASHSEED": pythonhashseed,
        "PYTHONPATH": str(TESTS_DIR),
    }
    result = subprocess.run(  # noqa: S603 - fixed interpreter, fixed code, no shell
        [sys.executable, "-c", _SUBPROCESS_CODE, str(seed)],
        capture_output=True,
        text=True,
        check=True,
        env=environment,
        cwd=str(TESTS_DIR),
    )
    return result.stdout.strip().splitlines()[-1]


def test_same_seed_produces_identical_store_in_process() -> None:
    sources = default_sources()
    first = generate_store(sources, make_settings(datagen_seed=123))
    second = generate_store(sources, make_settings(datagen_seed=123))
    assert store_digest(first) == store_digest(second)
    assert first.customers.equals(second.customers)
    assert first.transactions.equals(second.transactions)


def test_same_seed_identical_digest_across_pythonhashseed_values() -> None:
    first = _digest_in_subprocess(seed=123, pythonhashseed="11")
    second = _digest_in_subprocess(seed=123, pythonhashseed="97")
    assert first == second


def test_different_seed_changes_digest() -> None:
    baseline = _digest_in_subprocess(seed=123, pythonhashseed="11")
    altered = _digest_in_subprocess(seed=124, pythonhashseed="11")
    assert baseline != altered


def test_coupling_setting_changes_digest_same_seed() -> None:
    sources = default_sources()
    neutral = generate_store(sources, make_settings(qoe_churn_coupling=0.0))
    coupled = generate_store(sources, make_settings(qoe_churn_coupling=0.9))
    assert store_digest(neutral) != store_digest(coupled)
