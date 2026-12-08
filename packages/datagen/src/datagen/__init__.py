"""The synthetic-store generator package: the seed Job's public surface.

The Job runs ``python -m datagen`` (see :mod:`datagen.__main__`); programmatic
consumers (tests, tooling) drive the same pipeline through
:func:`generate_store` (deterministic generation from the three source
frames), :func:`fetch_source_frames` (the HuggingFace download seam) and
:func:`seed_store` (the idempotent marker-keyed load). The store this package
produces satisfies ``contracts/schema.sql`` exactly: customers is
billing-cycle grain with per-customer constants, transactions carry the RAFM
features plus the soft ``customer_id`` reference.
"""

from datagen.join import GeneratedStore, generate_store, store_digest
from datagen.load import GENERATOR_VERSION, config_fingerprint, seed_store
from datagen.settings import DatagenSettings
from datagen.sources import (
    DatasetLoader,
    EmpiricalClasses,
    SourceFrames,
    fetch_source_frames,
)
from datagen.wait import check_schema_ready, wait_for_schema

__all__ = [
    "GENERATOR_VERSION",
    "DatagenSettings",
    "DatasetLoader",
    "EmpiricalClasses",
    "GeneratedStore",
    "SourceFrames",
    "check_schema_ready",
    "config_fingerprint",
    "fetch_source_frames",
    "generate_store",
    "seed_store",
    "store_digest",
    "wait_for_schema",
]
