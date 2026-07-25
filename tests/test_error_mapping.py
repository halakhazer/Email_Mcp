"""Tests for HTTP-error -> ProviderError mapping."""

from __future__ import annotations

from email_mcp.errors import (
    AuthError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    UpstreamError,
    map_http_error,
)


def _gmail_error(msg: str) -> dict:
    return {"error": {"message": msg}}


def test_401_maps_to_auth_error():
    err = map_http_error(401, _gmail_error("Invalid credentials"))
    assert isinstance(err, AuthError)
    assert "Invalid credentials" in err.user_message


def test_403_maps_to_permission_denied():
    err = map_http_error(403, _gmail_error("Insufficient permission"))
    assert isinstance(err, PermissionDeniedError)


def test_404_maps_to_not_found():
    err = map_http_error(404, _gmail_error("Not Found"))
    assert isinstance(err, NotFoundError)


def test_429_maps_to_rate_limit_with_retry_after():
    err = map_http_error(429, _gmail_error("Rate limited"), {"Retry-After": "30"})
    assert isinstance(err, RateLimitError)
    assert err.retry_after == 30.0


def test_429_without_retry_after_is_none():
    err = map_http_error(429, _gmail_error("Rate limited"), {})
    assert isinstance(err, RateLimitError)
    assert err.retry_after is None


def test_500_maps_to_upstream():
    err = map_http_error(500, _gmail_error("Server error"))
    assert isinstance(err, UpstreamError)


def test_502_maps_to_upstream():
    err = map_http_error(502, {})
    assert isinstance(err, UpstreamError)


def test_error_carries_user_message():
    err = map_http_error(403, _gmail_error("nope"))
    assert err.user_message
    assert err.code == "permission_denied"