"""HTTP client policy tests (public surface only)."""

from __future__ import annotations

import httpx
import pytest

from common.http import create_async_client


class TestCreateAsyncClient:
    def test_timeout_is_explicit_and_exact(self) -> None:
        # The policy: never httpx's implicit 5s default — always the caller's
        # component-configured timeout, applied to every phase.
        client = create_async_client(timeout_seconds=12.5)
        assert isinstance(client.timeout, httpx.Timeout)
        assert client.timeout.read == 12.5
        assert client.timeout.write == 12.5
        assert client.timeout.connect == 12.5

    def test_redirects_are_not_followed(self) -> None:
        client = create_async_client(timeout_seconds=5.0)
        assert client.follow_redirects is False

    def test_non_positive_timeout_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="positive"):
            create_async_client(timeout_seconds=0)

    async def test_client_closes_cleanly(self) -> None:
        client = create_async_client(timeout_seconds=5.0)
        await client.aclose()
