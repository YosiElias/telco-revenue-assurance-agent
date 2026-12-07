"""Injectable time source for TTL and expiry logic.

Two components keep TTL'd in-process state — the prediction cache (keyed with
``MODEL_SERVING_VERSION``, TTL from settings) and the backend's lightweight
reference store for bulky tool results — and both must be testable with a
mocked clock. Depending on ``datetime.now()`` directly makes that impossible;
depending on :class:`common.clock.Clock` makes it a constructor argument.

The real implementation is UTC-aware everywhere: naive datetimes comparing
against aware ones silently misbehave, and cluster logs are read across time
zones.
"""

from __future__ import annotations

import datetime
from typing import Protocol


class Clock(Protocol):
    """A readable time source; ``now()`` returns timezone-aware UTC."""

    def now(self) -> datetime.datetime:
        """Return the current instant, timezone-aware."""
        ...


class SystemClock:
    """Production Clock backed by the system clock."""

    def now(self) -> datetime.datetime:
        """Return the current UTC instant."""
        return datetime.datetime.now(datetime.UTC)
