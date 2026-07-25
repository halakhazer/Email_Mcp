"""Provider-agnostic error taxonomy for the email MCP server.

Every failure that reaches a tool is one of these. The server layer
translates a ProviderError into a FastMCP ToolError so the client sees a
clean, meaningful message, never a raw stack trace or a silent empty result.

`map_http_error` is the single place that turns a provider HTTP failure
into the right subclass. Adding a new provider means writing one of these
mappers, not scattering status-code checks through the code.
"""

from __future__ import annotations


class ProviderError(Exception):
    """Base for every provider failure.

    Attributes:
        user_message: safe to show a user / return as a tool error.
        code: short machine-readable string for logging and tests.
    """

    code: str = "provider_error"

    def __init__(self, user_message: str) -> None:
        super().__init__(user_message)
        self.user_message = user_message


class AuthError(ProviderError):
    """401 after a refresh attempt, or credentials that can't be refreshed."""

    code = "auth_error"


class PermissionDeniedError(ProviderError):
    """403, the account lacks permission or the scope is insufficient."""

    code = "permission_denied"


class RateLimitError(ProviderError):
    """429, too many requests. Carries retry_after seconds when provided."""

    code = "rate_limited"

    def __init__(self, user_message: str, retry_after: float | None = None) -> None:
        super().__init__(user_message)
        self.retry_after = retry_after


class UpstreamError(ProviderError):
    """5xx, the provider had a server-side failure."""

    code = "upstream_error"


class NetworkError(ProviderError):
    """Timeout or connection failure reaching the provider."""

    code = "network_error"


class NotFoundError(ProviderError):
    """404, the requested message/thread does not exist."""

    code = "not_found"


class ValidationError(ProviderError):
    """Bad input: malformed recipient, invalid date range, etc."""

    code = "validation_error"


def map_http_error(status: int, body: dict | None, headers=None) -> ProviderError:
    """Turn a provider HTTP failure into the right ProviderError subclass.

    Args:
        status: HTTP status code.
        body: parsed JSON error body, if any (used for provider messages).
        headers: response headers, used to read Retry-After on 429.
    """
    body = body or {}
    # Gmail nests the human message at body["error"]["message"].
    detail = ""
    err = body.get("error")
    if isinstance(err, dict):
        detail = err.get("message", "")
    elif isinstance(err, str):
        detail = err

    if status == 401:
        return AuthError(detail or "Authentication failed.")
    if status == 403:
        return PermissionDeniedError(
            detail or "Permission denied — check account access and scopes."
        )
    if status == 404:
        return NotFoundError(detail or "The requested message was not found.")
    if status == 429:
        retry_after = None
        if headers is not None:
            raw = headers.get("Retry-After")
            if raw is not None:
                try:
                    retry_after = float(raw)
                except (TypeError, ValueError):
                    retry_after = None
        return RateLimitError(detail or "Rate limited by the provider.", retry_after)
    if 500 <= status < 600:
        return UpstreamError(detail or f"Provider server error ({status}).")
    return ProviderError(detail or f"Unexpected provider error ({status}).")