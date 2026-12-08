"""Background scoring runs: an ``asyncio.Queue`` with a single worker.

The trigger route creates the run record via data-api and enqueues its id;
the worker picks it up and drives a batched full-store run — churn, QoE and
fraud per customer batch — persisting progress and predictions per batch so
a run survives a backend restart in its last persisted state (v1 does not
resume it; re-triggering starts a new run). Model-endpoint failures surface
as per-record errors (``failed_customers``) per ``contracts/errors.md`` §4 —
the run continues; database failures fail the run. The worker is a plain
asyncio task on the app loop, never a thread pool, and stop is honored
within one poll interval.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from uuid import UUID

from api.agent.tools import DataServiceFactory
from common.errors import NotFoundError, UpstreamUnavailableError
from data import CustomerFilters, PredictionWrite
from predictions import PredictionTools

#: How long the worker waits on the queue before re-checking the stop flag.
WORKER_POLL_INTERVAL_SECONDS = 0.1

_LOGGER = logging.getLogger(__name__)


def _chunks(items: Sequence[str], size: int) -> list[list[str]]:
    """Split the customer ids into scoring batches."""
    return [list(items[index : index + size]) for index in range(0, len(items), size)]


class ScoringRunner:
    """Executes one scoring run end to end against data-api and the tools."""

    def __init__(
        self,
        *,
        service_factory: DataServiceFactory,
        prediction_tools: PredictionTools,
        batch_size: int,
    ) -> None:
        """Capture the data provider, the prediction tools and the batch size."""
        self._service_factory = service_factory
        self._prediction_tools = prediction_tools
        self._batch_size = batch_size

    async def process(self, run_id: UUID) -> None:
        """Run one job, mapping failures per the error contract (never raises)."""
        try:
            await self._process(run_id)
        except NotFoundError:
            _LOGGER.warning(
                "scoring run disappeared; dropping the job", extra={"run_id": str(run_id)}
            )
        except UpstreamUnavailableError as exc:
            # Model-endpoint failures are isolated per batch inside _score_batch;
            # anything reaching here (a database failure) fails the run.
            await self._fail(run_id, f"{exc.dependency.value} unavailable: {exc.message}")
        except Exception:
            _LOGGER.exception("scoring run failed", extra={"run_id": str(run_id)})
            await self._fail(run_id, "internal error while scoring")

    async def _process(self, run_id: UUID) -> None:
        """Run the happy path: mark processing, score in batches, complete."""
        async with self._service_factory() as service:
            await service.update_scoring_run(run_id, status="processing")
        customer_ids = await self._all_customer_ids()
        async with self._service_factory() as service:
            await service.update_scoring_run(run_id, total_customers=len(customer_ids))
        processed = 0
        failed = 0
        for batch in _chunks(customer_ids, self._batch_size):
            writes, batch_failed = await self._score_batch(batch)
            processed += len(batch)
            failed += batch_failed
            async with self._service_factory() as service:
                if writes:
                    await service.record_predictions(run_id, writes)
                await service.update_scoring_run(
                    run_id, processed_customers=processed, failed_customers=failed
                )
        async with self._service_factory() as service:
            await service.update_scoring_run(run_id, status="completed", finished=True)
        _LOGGER.info(
            "scoring run completed",
            extra={"run_id": str(run_id), "processed": processed, "failed": failed},
        )

    async def _all_customer_ids(self) -> list[str]:
        """Return the full customer id space (the customer-batch iteration)."""
        async with self._service_factory() as service:
            rows = await service.search_customers(CustomerFilters(), fields=["CustomerID"])
        return list(dict.fromkeys(row.CustomerID for row in rows if row.CustomerID))

    async def _score_batch(self, customer_ids: list[str]) -> tuple[list[PredictionWrite], int]:
        """Score one batch; per-record errors isolate, availability errors mark failed."""
        writes: list[PredictionWrite] = []
        failed: set[str] = set()
        churn_results = await self._safe_predict(
            "predict_churn", self._prediction_tools.predict_churn, customer_ids
        )
        if churn_results is None:
            failed.update(customer_ids)
        else:
            for churn_item in churn_results:
                if (
                    churn_item.status == "error"
                    or churn_item.label is None
                    or churn_item.churn_probability is None
                ):
                    failed.add(churn_item.customer_id)
                else:
                    writes.append(
                        PredictionWrite(
                            model="churn",
                            customer_id=churn_item.customer_id,
                            label=churn_item.label,
                            score=churn_item.churn_probability,
                        )
                    )
        qoe_results = await self._safe_predict(
            "predict_qoe", self._prediction_tools.predict_qoe, customer_ids
        )
        if qoe_results is None:
            failed.update(customer_ids)
        else:
            for qoe_item in qoe_results:
                if qoe_item.status == "error" or qoe_item.qoe is None:
                    failed.add(qoe_item.customer_id)
                else:
                    writes.append(
                        PredictionWrite(
                            model="qoe",
                            customer_id=qoe_item.customer_id,
                            label="QoE",
                            score=qoe_item.qoe,
                        )
                    )
        await self._score_fraud(customer_ids, writes, failed)
        return writes, len(failed)

    async def _score_fraud(
        self, customer_ids: list[str], writes: list[PredictionWrite], failed: set[str]
    ) -> None:
        """Score the batch's transactions for fraud (transaction grain)."""
        async with self._service_factory() as service:
            transactions = await service.fetch_transactions_by_customer(customer_ids)
        # Full-row fetch: every transaction carries its identity.
        transaction_ids = [row.id for row in transactions if row.id is not None]
        fraud_results = await self._safe_predict(
            "predict_fraud", self._prediction_tools.predict_fraud, transaction_ids
        )
        if fraud_results is None:
            failed.update(row.customer_id for row in transactions if row.customer_id is not None)
            return
        for fraud_item in fraud_results:
            if (
                fraud_item.status == "error"
                or fraud_item.label is None
                or fraud_item.fraud_probability is None
            ):
                failed.add(fraud_item.customer_id)
            else:
                writes.append(
                    PredictionWrite(
                        model="fraud",
                        customer_id=fraud_item.customer_id,
                        transaction_id=fraud_item.transaction_id,
                        label=fraud_item.label,
                        score=fraud_item.fraud_probability,
                    )
                )

    async def _safe_predict[T, R](
        self,
        tool_name: str,
        call: Callable[[list[T]], Awaitable[list[R]]],
        inputs: list[T],
    ) -> list[R] | None:
        """Run one model tool; an availability failure marks the inputs failed.

        Model-endpoint unavailability during a run is per-record error data
        (``failed_customers``), not a run failure — the trigger already
        returned 202 (contracts/errors.md §4).
        """
        try:
            return await call(inputs)
        except UpstreamUnavailableError as exc:
            _LOGGER.warning(
                "model endpoint unavailable during scoring run; marking inputs failed",
                extra={
                    "tool": tool_name,
                    "dependency": exc.dependency.value,
                    "inputs": len(inputs),
                },
            )
            return None

    async def _fail(self, run_id: UUID, message: str) -> None:
        """Best-effort persistence of a failed run state."""
        with contextlib.suppress(Exception):
            async with self._service_factory() as service:
                await service.update_scoring_run(
                    run_id, status="failed", error=message, finished=True
                )


class ScoringQueue:
    """The single-worker job queue; run state lives in PostgreSQL via data-api."""

    def __init__(
        self,
        *,
        runner: ScoringRunner,
        poll_interval_seconds: float = WORKER_POLL_INTERVAL_SECONDS,
    ) -> None:
        """Capture the runner and the poll interval (tests shrink it)."""
        self._runner = runner
        self._poll_interval_seconds = poll_interval_seconds
        self._queue: asyncio.Queue[UUID] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._stopping = False

    def enqueue(self, run_id: UUID) -> None:
        """Put a run id on the queue; the worker picks it up (never blocks)."""
        self._queue.put_nowait(run_id)

    @property
    def started(self) -> bool:
        """True while the worker task is running."""
        return self._task is not None

    async def start(self) -> None:
        """Start the single worker task (lifespan startup, after the clients)."""
        if self._task is not None:
            raise RuntimeError("scoring queue already started")
        self._stopping = False
        # A fresh queue per start: asyncio queues bind to the loop that first
        # uses them, and a second lifespan cycle runs on a new loop. Startup
        # ordering guarantees enqueue only happens while serving (after start).
        self._queue = asyncio.Queue()
        self._task = asyncio.create_task(self._worker(), name="scoring-worker")

    async def stop(self) -> None:
        """Signal stop and await the worker (honored within one poll interval)."""
        task, self._task = self._task, None
        if task is None:
            return
        self._stopping = True
        try:
            await asyncio.wait_for(task, timeout=self._poll_interval_seconds + 30.0)
        except TimeoutError:
            task.cancel()
            with contextlib.suppress(BaseException):
                await task

    async def _worker(self) -> None:
        """Pull run ids forever; one job's failure never kills the worker."""
        while not self._stopping:
            try:
                run_id = await asyncio.wait_for(
                    self._queue.get(), timeout=self._poll_interval_seconds
                )
            except TimeoutError:
                continue
            _LOGGER.info("scoring worker picked up a run", extra={"run_id": str(run_id)})
            await self._runner.process(run_id)
