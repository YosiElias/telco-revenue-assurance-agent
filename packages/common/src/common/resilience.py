"""Bounded retry with backoff, and bounded polling waits.

Every "bounded" in the implementation spec routes through this module: the
data generator's HuggingFace downloads (bounded retry + backoff), the migration
and seed Jobs' readiness waits (bounded poll, non-zero exit on timeout), and
health checks that must fail within a deadline instead of hanging.

The bounds are caller-supplied and mandatory — an unbounded retry or wait is
precisely the failure mode this module exists to prevent.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


async def retry_with_backoff[T](
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int,
    base_delay: float,
    max_delay: float = 30.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
) -> T:
    """Call ``operation()`` up to ``attempts`` times with exponential backoff.

    Use for flaky outbound work (dataset downloads, storage liveness probes)
    where a transient failure should not fail the whole Job. Availability
    failures that must fail loudly (model endpoints, per
    contracts/prediction-tools-api.md) must NOT be wrapped in retries.

    Sleeps ``base_delay * 2**n`` seconds after the n-th failure, capped at
    ``max_delay``. Only exceptions in ``retry_on`` are retried; anything else
    propagates immediately. When every attempt fails, the last exception
    propagates so the caller sees the real cause.
    """
    if attempts < 1:
        msg = f"attempts must be >= 1, got {attempts}"
        raise ValueError(msg)
    if base_delay < 0 or max_delay < 0:
        msg = f"delays must be non-negative, got base_delay={base_delay}, max_delay={max_delay}"
        raise ValueError(msg)

    last_error: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except retry_on as error:
            last_error = error
            if attempt == attempts:
                break
            delay = min(base_delay * 2 ** (attempt - 1), max_delay)
            logger.warning(
                "attempt %d/%d failed (%s: %s); retrying in %.2fs",
                attempt,
                attempts,
                type(error).__name__,
                error,
                delay,
            )
            await asyncio.sleep(delay)
    if last_error is None:
        # Unreachable: attempts >= 1 and the loop only exits after catching one.
        msg = "retry loop ended without catching an exception"
        raise RuntimeError(msg)
    raise last_error


async def wait_until(
    predicate: Callable[[], Awaitable[bool]],
    *,
    timeout_seconds: float,
    poll_interval: float = 1.0,
    description: str = "condition",
) -> None:
    """Poll ``predicate()`` until it returns True, or raise TimeoutError.

    Use for readiness gating: schema readiness before seeding, database
    reachability before migrating, storage liveness before publishing. The
    predicate is awaited at least once. On timeout, ``TimeoutError`` carries
    ``description`` so the failing Job's log names what it was waiting for.
    """
    if timeout_seconds <= 0:
        msg = f"timeout_seconds must be positive, got {timeout_seconds}"
        raise ValueError(msg)
    if poll_interval <= 0:
        msg = f"poll_interval must be positive, got {poll_interval}"
        raise ValueError(msg)

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_seconds
    while True:
        if await predicate():
            return
        if loop.time() >= deadline:
            msg = f"Timed out after {timeout_seconds:.1f}s waiting for {description}"
            raise TimeoutError(msg)
        await asyncio.sleep(min(poll_interval, max(deadline - loop.time(), 0.0)))
