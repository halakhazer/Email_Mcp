"""Thin async HTTP client for the Gmail REST API.

This is the ONLY place that speaks HTTP to Google. It handles four
cross-cutting concerns so the provider layer above it doesn't have to:

  1. Auth: attaches a fresh bearer token to every request.
  2. 401 recovery: if a token expired mid-flight, force one refresh and
     retry the request exactly once.
  3. Backoff: retry 429 and 5xx a few times with exponential delay.
  4. Error mapping: turn any other HTTP failure into our ProviderError
     taxonomy, so callers never see a raw httpx exception or a stack trace.

The httpx.AsyncClient is created once (on server startup) and reused for
every call, not created per request. Connection pooling and keep-alive
depend on that reuse.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from email_mcp.auth.google_oauth import TokenStore
from email_mcp.errors import (
    NetworkError,
    RateLimitError,
    UpstreamError,
    map_http_error,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"

# Retry tuning for transient failures (429 / 5xx).
MAX_RETRIES = 3
BASE_BACKOFF_SECONDS = 0.5


class GmailHttpClient:
    """Async wrapper over Gmail's REST endpoints with auth and resilience.

    Args:
        token_store: supplies and refreshes the OAuth access token.
        client: a shared httpx.AsyncClient owned by the caller (created on
            startup, closed on shutdown).
    """

    def __init__(self, token_store: TokenStore, client: httpx.AsyncClient) -> None:
        self._tokens = token_store
        self._client = client

    async def _auth_header(self) -> dict[str, str]:
        token = await self._tokens.access_token()
        return {"Authorization": f"Bearer {token}"}

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None,
    ) -> dict:
        """Make one Gmail API call and return the parsed JSON body.

        Handles a single 401 refresh-retry, backoff on 429/5xx, and maps
        every remaining failure to a ProviderError.

        Args:
            method: HTTP verb, e.g. "GET" or "POST".
            path: path relative to BASE_URL, e.g. "/messages".
            params: query-string parameters.
            json: JSON request body (for POST).

        Returns:
            The parsed JSON response body as a dict.

        Raises:
            ProviderError (or a subclass) on any failure.
        """
        url = f"{BASE_URL}{path}"
        last_exc: Exception | None = None

        for attempt in range(MAX_RETRIES):
            try:
                resp = await self._send_with_refresh(method, url, params, json)
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                # Network-level failure: retry with backoff, then give up.
                last_exc = exc
                logger.warning("Network error on %s %s: %s", method, path, exc)
                await self._backoff(attempt)
                continue

            # Success.
            if resp.status_code < 400:
                # 204 No Content and empty bodies -> return {}.
                if not resp.content:
                    return {}
                return resp.json()

            # 429 / 5xx: transient, back off and retry.
            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                last_exc = self._error_from_response(resp)
                logger.warning(
                    "Retryable %s on %s %s (attempt %d/%d)",
                    resp.status_code, method, path, attempt + 1, MAX_RETRIES,
                )
                await self._backoff(attempt, resp)
                continue

            # Everything else (403, 404, 400, ...): map and raise now.
            raise self._error_from_response(resp)

        # Ran out of retries.
        if isinstance(last_exc, (httpx.TimeoutException, httpx.ConnectError)):
            raise NetworkError(
                "Could not reach Gmail after several attempts."
            ) from last_exc
        if isinstance(last_exc, (RateLimitError, UpstreamError)):
            raise last_exc
        raise UpstreamError("Gmail request failed after several attempts.")

    async def _send_with_refresh(
        self, method: str, url: str, params: dict | None, json: dict | None
    ) -> httpx.Response:
        """Send one request, transparently refreshing the token once on a 401.

        This lives outside the backoff loop's MAX_RETRIES budget: an expired
        token is an expected, cheap-to-fix case, not a transient failure, so
        it shouldn't cost one of the request's 429/5xx retry attempts.
        """
        headers = await self._auth_header()
        resp = await self._client.request(
            method, url, params=params, json=json, headers=headers
        )
        if resp.status_code != 401:
            return resp

        # Token may have expired between mint and use. Refresh once and
        # retry; if the refresh itself fails it raises AuthError, which
        # propagates straight out (not retried).
        logger.info("401 received; forcing token refresh and retrying once.")
        await self._tokens.access_token()
        headers = await self._auth_header()
        return await self._client.request(
            method, url, params=params, json=json, headers=headers
        )

    def _error_from_response(self, resp: httpx.Response):
        """Parse a failed response body and map it to a ProviderError."""
        try:
            body = resp.json()
        except ValueError:
            body = {}
        return map_http_error(resp.status_code, body, resp.headers)

    async def _backoff(self, attempt: int, resp: httpx.Response | None = None) -> None:
        """Sleep before a retry: honor Retry-After if present, else exponential."""
        delay = BASE_BACKOFF_SECONDS * (2 ** attempt)
        if resp is not None:
            retry_after = resp.headers.get("Retry-After")
            if retry_after:
                try:
                    delay = max(delay, float(retry_after))
                except ValueError:
                    pass
        await asyncio.sleep(delay)

    # -- thin verb helpers ----------------------------------------------------

    async def get(self, path: str, *, params: dict | None = None) -> dict:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, *, json: dict | None = None) -> dict:
        return await self.request("POST", path, json=json)