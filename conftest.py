from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress

import pytest


@pytest.fixture(autouse=True)
async def wake_async_sqlite() -> AsyncIterator[None]:
    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(0.01)

    task = asyncio.create_task(heartbeat())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
