"""Bounded retry and bounded wait tests."""

from __future__ import annotations

import asyncio

import pytest

from common.resilience import retry_with_backoff, wait_until


class FlakyOperation:
    """Fails `failures` times, then succeeds; records call count."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.failures:
            msg = f"transient failure {self.calls}"
            raise ConnectionError(msg)
        return "ok"


class TestRetryWithBackoff:
    async def test_succeeds_after_transient_failures(self) -> None:
        operation = FlakyOperation(failures=2)
        result = await retry_with_backoff(
            operation, attempts=5, base_delay=0.0, retry_on=(ConnectionError,)
        )
        assert result == "ok"
        assert operation.calls == 3

    async def test_exhaustion_reraises_the_last_error(self) -> None:
        operation = FlakyOperation(failures=100)
        with pytest.raises(ConnectionError, match="transient failure 3"):
            await retry_with_backoff(
                operation, attempts=3, base_delay=0.0, retry_on=(ConnectionError,)
            )
        assert operation.calls == 3

    async def test_non_retryable_errors_propagate_immediately(self) -> None:
        calls = 0

        async def operation() -> int:
            nonlocal calls
            calls += 1
            raise ValueError("not retryable")

        with pytest.raises(ValueError, match="not retryable"):
            await retry_with_backoff(
                operation, attempts=5, base_delay=0.0, retry_on=(ConnectionError,)
            )
        assert calls == 1

    async def test_backoff_delay_is_exponential_and_capped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps: list[float] = []

        async def record_sleep(delay: float) -> None:
            sleeps.append(delay)

        monkeypatch.setattr(asyncio, "sleep", record_sleep)
        operation = FlakyOperation(failures=100)
        with pytest.raises(ConnectionError):
            await retry_with_backoff(
                operation,
                attempts=4,
                base_delay=1.0,
                max_delay=2.5,
                retry_on=(ConnectionError,),
            )
        # delays after failures 1, 2, 3: 1.0, 2.0, then 4.0 capped at 2.5
        assert sleeps == [1.0, 2.0, 2.5]

    async def test_success_on_first_attempt_does_not_sleep(self) -> None:
        operation = FlakyOperation(failures=0)
        result = await retry_with_backoff(
            operation, attempts=3, base_delay=1.0, retry_on=(ConnectionError,)
        )
        assert result == "ok"
        assert operation.calls == 1

    async def test_attempts_below_one_is_rejected(self) -> None:
        async def operation() -> int:
            return 1

        with pytest.raises(ValueError, match="attempts"):
            await retry_with_backoff(operation, attempts=0, base_delay=0.0)


class TestWaitUntil:
    async def test_returns_once_predicate_is_true(self) -> None:
        checks = 0

        async def becomes_ready() -> bool:
            nonlocal checks
            checks += 1
            return checks >= 2

        await wait_until(becomes_ready, timeout_seconds=5.0, poll_interval=0.001)
        assert checks == 2

    async def test_immediate_success_does_not_sleep(self) -> None:
        async def ready() -> bool:
            return True

        await wait_until(ready, timeout_seconds=1.0, poll_interval=0.01)

    async def test_timeout_raises_with_the_description(self) -> None:
        async def never() -> bool:
            return False

        with pytest.raises(TimeoutError, match="waiting for schema readiness"):
            await wait_until(
                never, timeout_seconds=0.05, poll_interval=0.02, description="schema readiness"
            )

    async def test_predicate_is_polled_at_least_once_before_timeout(self) -> None:
        calls = 0

        async def never() -> bool:
            nonlocal calls
            calls += 1
            return False

        with pytest.raises(TimeoutError):
            await wait_until(never, timeout_seconds=0.01, poll_interval=0.05)
        assert calls >= 1

    async def test_non_positive_timeout_is_rejected(self) -> None:
        async def ready() -> bool:
            return True

        with pytest.raises(ValueError, match="timeout"):
            await wait_until(ready, timeout_seconds=0.0)
