"""Settings for the synthetic-store generator.

Every configurable value is an environment variable declared in the
data-generator work unit's ``env_vars`` (rendered from Helm values).
``DatagenSettings`` is instantiated inside the Job entrypoint
(:mod:`datagen.__main__`) — startup code, never import time — so a bad value
fails there with an error naming the variable. Internal tuning values that are
not deployment configuration (retry bounds, poll intervals, chunk sizes, the
region grid shape) are module constants in the modules that own them.

The generation-relevant fields (seed, coupling, dataset ids, the
transactions-per-customer bound) form the configuration fingerprint that keys
the seed marker's idempotency decision (see :mod:`datagen.load`): changing any
of them replaces the store instead of being silently ignored.
"""

from __future__ import annotations

from pydantic import Field

from common.settings import BaseAppSettings


class DatagenSettings(BaseAppSettings):
    """Generator environment settings (the data-generator work unit's ``env_vars``)."""

    # Determinism: one fixed seed feeds every sampling decision (numpy
    # default_rng). Same seed + same datasets -> byte-identical store, across
    # processes and PYTHONHASHSEED values.
    datagen_seed: int = 42
    # Strength of the intentional QoE-churn regional coupling, 0 (no
    # association) to 1 (maximal). Tunable, documented, never a secret.
    qoe_churn_coupling: float = Field(default=0.5, ge=0.0, le=1.0)
    # HuggingFace dataset ids; downloaded at run time inside the Job.
    churn_dataset: str = "Omer1234567/telco-churn-synthetic"
    rafm_dataset: str = "fenar/revenue_assurance"
    starlink_dataset: str = "fenar/starlink"
    # Upper bound on transactions assigned to one customer. The real datasets
    # (1M RAFM rows over ~27.8k customers, ~36 each) fit under the default 40;
    # a config that cannot hold the join fails generation loudly instead of
    # silently dropping transactions.
    datagen_max_tx_per_customer: int = Field(default=40, ge=1)

    def generation_config(self) -> dict[str, int | float | str]:
        """Return the generation-relevant configuration, canonical-JSON ready.

        The load module hashes exactly this mapping: any change to these
        values must replace the seeded store, so the set of fields here is the
        set of fields that can alter generated rows.
        """
        return {
            "datagen_seed": self.datagen_seed,
            "qoe_churn_coupling": self.qoe_churn_coupling,
            "churn_dataset": self.churn_dataset,
            "rafm_dataset": self.rafm_dataset,
            "starlink_dataset": self.starlink_dataset,
            "datagen_max_tx_per_customer": self.datagen_max_tx_per_customer,
        }
