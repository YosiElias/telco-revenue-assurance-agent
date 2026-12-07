"""The one HTTP client policy for outbound calls from Python packages.

httpx's defaults are wrong for this application in two ways: its implicit
timeout is 5 seconds (too short for model inference and far too short for LLM
turns), and its default connection pool is unbounded. Every component that
talks HTTP builds its client through :func:`create_async_client` so the policy
lives in exactly one place:

- an **explicit total timeout**, always passed by the caller — never the
  implicit default, never a client per call;
- bounded connection pooling with keep-alives;
- TLS verification stays **on** (a client that needs it off for an in-cluster
  hop must say so at its own call site, with a documented reason);
- redirects are not followed (an API endpoint answering 3xx is a bug to surface,
  not to chase).

Retry policy is deliberately *not* baked into the client: prediction calls
must not retry (the cache absorbs repeats, per
contracts/prediction-tools-api.md), while bounded retry with backoff belongs to
the caller — see :func:`common.resilience.retry_with_backoff`.
"""

from __future__ import annotations

import httpx

DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_CONNECTIONS = 100
MAX_KEEPALIVE_CONNECTIONS = 20


def create_async_client(timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> httpx.AsyncClient:
    """Build an ``httpx.AsyncClient`` under the shared HTTP policy.

    Use when a package creates its long-lived outbound client (one per backend,
    started/stopped by the owning application's lifespan — never per call).
    ``timeout_seconds`` is the total request timeout; pick it from the owning
    component's settings (e.g. ``PREDICTION_TIMEOUT_SECONDS``).
    """
    if timeout_seconds <= 0:
        msg = f"timeout_seconds must be positive, got {timeout_seconds}"
        raise ValueError(msg)
    return httpx.AsyncClient(
        timeout=timeout_seconds,
        limits=httpx.Limits(
            max_connections=MAX_CONNECTIONS,
            max_keepalive_connections=MAX_KEEPALIVE_CONNECTIONS,
        ),
        follow_redirects=False,
    )
