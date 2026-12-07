# packages/common — public API

**If a symbol is not in this file, it is private.** Component subagents
consume `common` through this index only — never read or import from its
source internals. Import as `from common import ...` or
`from common.<module> import ...`.

## common.models

### `BaseModel`

```python
class BaseModel(pydantic.BaseModel)
```

Base for every DTO crossing a package boundary; carries the single
serialization policy: field names verbatim (no aliasing or case transforms),
ISO 8601 datetimes, enums by value, `None` emitted as `null` (never omitted),
unknown fields rejected (`extra="forbid"`).

Use for every record/schema type a package returns or accepts at its public
boundary — including fakes.

```python
from common.models import BaseModel


class CustomerSummary(BaseModel):
    CustomerID: str
    dollar_weight: float
```

## common.errors

The exception hierarchy and the structured error envelope from
`contracts/errors.md`. Raise these — never a bare `Exception`.

### `ErrorCode`

```python
class ErrorCode(StrEnum):
    VALIDATION_ERROR | NOT_FOUND | UPSTREAM_UNAVAILABLE | INTERNAL_ERROR
```

Stable machine-readable codes; exactly the four in the contract.

### `UpstreamDependency`

```python
class UpstreamDependency(StrEnum):
    DATABASE | OGX | CHURN_MODEL | FRAUD_MODEL | QOE_MODEL
```

The dependency a 503 blames; values are the contract's `details[0].field`
names (`database`, `ogx`, `churn-model`, `fraud-model`, `qoe-model`).

### `ErrorDetail`

```python
class ErrorDetail(BaseModel):
    field: str
    message: str
```

One structured detail entry (a failing request field, or the failing upstream).

### `ErrorEnvelope`

```python
class ErrorEnvelope(BaseModel):
    code: ErrorCode
    message: str
    details: list[ErrorDetail] | None
```

The exact JSON shape of every error response.

### `QuickstartError`

```python
class QuickstartError(Exception):
    code: ErrorCode
    http_status: int
    message: str
    details: list[ErrorDetail] | None
    def __init__(self, message: str, *, details: Sequence[ErrorDetail] | None = None) -> None
    def envelope(self) -> ErrorEnvelope
```

Base of the hierarchy; the HTTP layer maps any subclass onto the envelope via
`code` / `http_status` / `envelope()`.

### `ValidationError`

```python
class ValidationError(QuickstartError)   # code VALIDATION_ERROR, HTTP 400
```

Raised deliberately by application code for invalid request data or an
unknown whitelisted field/filter name — distinct from `pydantic.ValidationError`
(a parsing failure); both map to 400.

### `NotFoundError`

```python
class NotFoundError(QuickstartError)     # code NOT_FOUND, HTTP 404
```

A referenced resource (run id, session id) does not exist.

### `UpstreamUnavailableError`

```python
class UpstreamUnavailableError(QuickstartError)  # code UPSTREAM_UNAVAILABLE, HTTP 503
    def __init__(self, dependency: UpstreamDependency, message: str) -> None
    dependency: UpstreamDependency
```

A dependency is unreachable or timed out; the dependency lands in
`details[0].field`. The only retryable class — clients retry 503 with backoff,
never 4xx.

### `InternalError`

```python
class InternalError(QuickstartError)     # code INTERNAL_ERROR, HTTP 500
```

An unexpected server-side failure.

### `internal_error_envelope`

```python
def internal_error_envelope() -> ErrorEnvelope
```

The fixed generic 500 envelope (`"Unexpected server error"`, `details=None`).
Use when mapping an unclassified exception at the request boundary — never
leak the original message.

```python
from common.errors import NotFoundError, UpstreamDependency, UpstreamUnavailableError

raise NotFoundError("no scoring run with this id")
raise UpstreamUnavailableError(UpstreamDependency.QOE_MODEL, "predictor unreachable")
```

## common.settings

### `BaseAppSettings`

```python
class BaseAppSettings(pydantic_settings.BaseSettings)
```

Common base for every component's settings class: unknown environment
variables ignored (Kubernetes injects plenty), `.env` supported for local dev.
Declare required variables as fields without defaults and instantiate inside
startup code — never at import — so a missing variable fails at startup with
an error naming it. Never read `os.environ` directly.

```python
from common.settings import BaseAppSettings


class PredictionSettings(BaseAppSettings):
    churn_inference_url: str  # required
    prediction_timeout_seconds: float = 30.0
```

## common.http

### `create_async_client`

```python
def create_async_client(timeout_seconds: float = 30.0) -> httpx.AsyncClient
```

Builds an `httpx.AsyncClient` under the shared policy: the caller's explicit
total timeout (never httpx's implicit 5s default), bounded connection pool,
TLS verification on, redirects not followed.

Use when a package creates its long-lived outbound client — one per backend,
started/stopped by the owning application's lifespan, never one per call.
Retry policy is deliberately not included: wrap flaky-but-safe work in
`retry_with_backoff` yourself; never retry model-endpoint calls.

```python
from common.http import create_async_client

client = create_async_client(timeout_seconds=settings.prediction_timeout_seconds)
```

## common.resilience

### `retry_with_backoff`

```python
async def retry_with_backoff[T](
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int,
    base_delay: float,
    max_delay: float = 30.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
) -> T
```

Calls `operation()` up to `attempts` times, sleeping `base_delay * 2**n`
(capped at `max_delay`) between failures; the last exception propagates on
exhaustion.

Use for transient outbound flakiness (dataset downloads, storage liveness
probes) where the constraint says "bounded retry + backoff". Do not wrap
calls that must fail loudly (model endpoints).

```python
from common.resilience import retry_with_backoff

data = await retry_with_backoff(download, attempts=4, base_delay=2.0, retry_on=(httpx.HTTPError,))
```

### `wait_until`

```python
async def wait_until(
    predicate: Callable[[], Awaitable[bool]],
    *,
    timeout_seconds: float,
    poll_interval: float = 1.0,
    description: str = "condition",
) -> None
```

Polls `predicate()` until True; raises `TimeoutError` (message carries
`description`) at the deadline. The predicate is awaited at least once.

Use for readiness gating (schema ready before seeding, database reachable
before migrating) — every "bounded wait, non-zero exit on timeout" constraint.

```python
from common.resilience import wait_until

await wait_until(schema_present, timeout_seconds=60.0, description="schema readiness")
```

## common.clock

### `Clock`

```python
class Clock(Protocol):
    def now(self) -> datetime.datetime: ...
```

Readable, timezone-aware UTC time source. Accept a `Clock` in any constructor
that computes TTLs or expiry, so tests can mock time instead of sleeping.

### `SystemClock`

```python
class SystemClock:
    def now(self) -> datetime.datetime
```

The production implementation.

```python
from common.clock import Clock, SystemClock


class PredictionCache:
    def __init__(self, clock: Clock = SystemClock()) -> None: ...
```

## common.logging

### `configure_logging`

```python
def configure_logging(level: str = "INFO") -> None
```

Installs the JSON formatter on the root logger (one format repo-wide);
idempotent. Call once at process startup (lifespan, Job `__main__`), never at
import.

### `log_scope`

```python
@contextlib.contextmanager
def log_scope(correlation_id: str | None = None) -> Iterator[None]
```

Runs a block under its own correlation id (fresh when omitted, continued when
passed) and restores the previous one after. Use around a request, a chat
turn, or a background task.

### `new_correlation_id` / `set_correlation_id` / `get_correlation_id`

```python
def new_correlation_id() -> str
def set_correlation_id(value: str) -> None
def get_correlation_id() -> str | None
```

Set/read the correlation id of the current async context (`contextvars`-backed
— concurrent tasks carry independent ids).

### `JsonFormatter`

```python
class JsonFormatter(logging.Formatter)
```

The single-line JSON format: `timestamp`, `level`, `logger`, `message`,
`correlation_id`, plus every `extra=` key, plus `exception` for `exc_info`.
Use directly only if a handler must be built by hand.

```python
import logging
from common.logging import configure_logging, log_scope

configure_logging("INFO")
with log_scope():
    logging.getLogger(__name__).info("run started", extra={"run_id": run_id})
```
