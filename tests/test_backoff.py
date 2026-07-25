"""Tests for 429/5xx backoff-and-retry in the Gmail HTTP client."""

from __future__ import annotations

import httpx
import pytest
import respx

from email_mcp.errors import RateLimitError
from email_mcp.providers.gmail.client import GmailHttpClient


class _FakeTokenStore:
    """Minimal token store, always returns a static token, no refresh."""

    async def access_token(self) -> str:
        return "fake-token"


PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"


@respx.mock
async def test_429_then_success_retries(monkeypatch):
    """A 429 followed by a 200 should succeed after one retry."""

    import email_mcp.providers.gmail.client as client_mod
    async def _no_sleep(*a, **k):
        return None
    monkeypatch.setattr(client_mod.asyncio, "sleep", _no_sleep)

    route = respx.get(PROFILE_URL)
    route.side_effect = [
        httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {"message": "slow down"}}),
        httpx.Response(200, json={"emailAddress": "me@example.com"}),
    ]

    async with httpx.AsyncClient() as http:
        client = GmailHttpClient(_FakeTokenStore(), http)
        result = await client.get("/profile")

    assert result["emailAddress"] == "me@example.com"
    assert route.call_count == 2  


@respx.mock
async def test_429_exhausts_retries_raises(monkeypatch):
    """Persistent 429s eventually raise RateLimitError, not hang forever."""
    import email_mcp.providers.gmail.client as client_mod
    async def _no_sleep(*a, **k):
        return None
    monkeypatch.setattr(client_mod.asyncio, "sleep", _no_sleep)

    respx.get(PROFILE_URL).mock(
        return_value=httpx.Response(429, json={"error": {"message": "nope"}})
    )

    async with httpx.AsyncClient() as http:
        client = GmailHttpClient(_FakeTokenStore(), http)
        with pytest.raises(RateLimitError):
            await client.get("/profile")


@respx.mock
async def test_500_retries_then_succeeds(monkeypatch):
    """A transient 5xx is retried like a 429."""
    import email_mcp.providers.gmail.client as client_mod
    async def _no_sleep(*a, **k):
        return None
    monkeypatch.setattr(client_mod.asyncio, "sleep", _no_sleep)

    route = respx.get(PROFILE_URL)
    route.side_effect = [
        httpx.Response(503, json={"error": {"message": "unavailable"}}),
        httpx.Response(200, json={"emailAddress": "me@example.com"}),
    ]

    async with httpx.AsyncClient() as http:
        client = GmailHttpClient(_FakeTokenStore(), http)
        result = await client.get("/profile")

    assert result["emailAddress"] == "me@example.com"
    assert route.call_count == 2