"""Structured logging for tool invocations.

Wraps each server tool so every call emits one JSON line to stderr with the
tool name, redacted arguments, outcome (ok/error), and latency in ms. This
gives an auditable trace of what the agent actually invoked.

"""

from __future__ import annotations

import functools
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

logger = logging.getLogger("email_mcp.tools")

# Argument names whose values should never be logged in full.
_SENSITIVE_KEYS = {"body", "raw", "access_token", "token"}
# Long string args are truncated so bodies/snippets don't bloat the logs.
_MAX_VALUE_LEN = 80

T = TypeVar("T")


def _redact(key: str, value: Any) -> Any:
    """Redact sensitive args and truncate long strings for logging."""
    if key in _SENSITIVE_KEYS:
        if isinstance(value, str):
            return f"<{len(value)} chars redacted>"
        return "<redacted>"
    if isinstance(value, str) and len(value) > _MAX_VALUE_LEN:
        return value[:_MAX_VALUE_LEN] + "..."
    return value


def _redact_kwargs(kwargs: dict) -> dict:
    return {k: _redact(k, v) for k, v in kwargs.items()}


def log_tool(func: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
    """Decorate an async tool to emit a structured log line per call."""

    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> T:
        start = time.perf_counter()
        record: dict[str, Any] = {
            "tool": func.__name__,
            "args": _redact_kwargs(kwargs),
        }
        try:
            result = await func(*args, **kwargs)
        except Exception as exc:
            record["outcome"] = "error"
            record["error"] = type(exc).__name__
            record["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
            logger.info(json.dumps(record))
            raise
        record["outcome"] = "ok"
        record["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
        logger.info(json.dumps(record))
        return result

    return wrapper