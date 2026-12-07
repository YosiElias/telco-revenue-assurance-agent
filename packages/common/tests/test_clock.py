"""Clock abstraction tests."""

from __future__ import annotations

import datetime

from common.clock import SystemClock


class TestSystemClock:
    def test_now_is_timezone_aware_utc(self) -> None:
        now = SystemClock().now()
        assert now.tzinfo is datetime.UTC

    def test_time_moves_forward(self) -> None:
        clock = SystemClock()
        first = clock.now()
        second = clock.now()
        assert second >= first
