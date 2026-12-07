"""Structured logging and correlation-id tests."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator

import pytest

from common.logging import (
    JsonFormatter,
    configure_logging,
    get_correlation_id,
    log_scope,
    new_correlation_id,
    set_correlation_id,
)


class _JsonListHandler(logging.Handler):
    """Collect formatted JSON lines in place of stdout."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def json_lines() -> Iterator[list[str]]:
    configure_logging("INFO")
    handler = _JsonListHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    yield handler.lines


class TestCorrelationId:
    def test_new_correlation_id_sets_and_returns_a_fresh_value(self) -> None:
        first = new_correlation_id()
        assert get_correlation_id() == first
        second = new_correlation_id()
        assert second != first
        assert get_correlation_id() == second

    def test_set_and_get_round_trip(self) -> None:
        set_correlation_id("abc123")
        assert get_correlation_id() == "abc123"

    def test_log_scope_restores_the_previous_id(self) -> None:
        set_correlation_id("outer")
        with log_scope():
            inner = get_correlation_id()
            assert inner is not None
            assert inner != "outer"
        assert get_correlation_id() == "outer"

    def test_log_scope_continues_an_existing_id(self) -> None:
        with log_scope("request-42"):
            assert get_correlation_id() == "request-42"

    async def test_concurrent_tasks_carry_independent_ids(self) -> None:
        seen: dict[str, str | None] = {}

        async def task(name: str) -> None:
            with log_scope(f"task-{name}"):
                await asyncio.sleep(0.01)
                seen[name] = get_correlation_id()

        set_correlation_id("before")
        await asyncio.gather(task("a"), task("b"))
        assert seen["a"] == "task-a"
        assert seen["b"] == "task-b"


class TestJsonFormat:
    def test_output_is_single_line_json_with_the_fixed_keys(self, json_lines: list[str]) -> None:
        set_correlation_id("corr-1")
        logging.getLogger("common.test").info("hello %s", "world")
        (line,) = json_lines
        payload = json.loads(line)
        assert payload["level"] == "INFO"
        assert payload["logger"] == "common.test"
        assert payload["message"] == "hello world"
        assert payload["correlation_id"] == "corr-1"
        assert "timestamp" in payload

    def test_extra_keys_are_carried_through(self, json_lines: list[str]) -> None:
        logging.getLogger("common.test").info("run started", extra={"run_id": "run-9"})
        payload = json.loads(json_lines[0])
        assert payload["run_id"] == "run-9"

    def test_exc_info_renders_into_an_exception_field(self, json_lines: list[str]) -> None:
        logger = logging.getLogger("common.test")
        try:
            msg = "boom"
            raise RuntimeError(msg)
        except RuntimeError:
            logger.exception("failed")
        payload = json.loads(json_lines[0])
        assert "RuntimeError: boom" in payload["exception"]

    def test_configure_logging_is_idempotent(self) -> None:
        configure_logging("INFO")
        configure_logging("INFO")
        assert len(logging.getLogger().handlers) == 1

    def test_level_is_applied(self, json_lines: list[str]) -> None:
        logging.getLogger().setLevel(logging.WARNING)
        logging.getLogger("common.test").info("this is below the level")
        assert json_lines == []
