"""FastMCP server exposing the mailbox as tools.

Design:
  * A lifespan context manager builds the shared resources ONCE at startup
    (httpx client, TokenStore, GmailProvider) and closes the httpx client at
    shutdown. 
  * The provider is held in a module-level holder set during lifespan. Tools
    read it from there. 
  * Tools are THIN: validate/delegate to the provider, then translate any
    ProviderError into a FastMCP ToolError. 

Transport is chosen at run time from settings (stdio default; http via env).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date

import httpx
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from email_mcp.auth.google_oauth import TokenStore
from email_mcp.config import settings
from email_mcp.errors import ProviderError, RateLimitError
from email_mcp.logging_setup import configure_logging
from email_mcp.models import EmailDetail, EmailPage, EmailThread, ReplyPreview, SendResult
from email_mcp.providers.base import EmailProvider
from email_mcp.providers.demo.provider import DemoProvider
from email_mcp.providers.gmail.client import GmailHttpClient
from email_mcp.providers.gmail.provider import GmailProvider
from email_mcp.tool_logging import log_tool

logger = logging.getLogger(__name__)


@dataclass
class AppResources:
    """Shared, process-lifetime resources built once in the lifespan."""

    provider: EmailProvider


class _Holder:
    """Module-level slot for the resources, set at startup, read by tools."""

    resources: AppResources | None = None


def _provider() -> EmailProvider:
    if _Holder.resources is None:
        raise ToolError("Server not initialized.")
    return _Holder.resources.provider


@asynccontextmanager
async def lifespan(_server: FastMCP) -> AsyncGenerator[None]:
    """Build resources on startup; tear down the httpx client on shutdown."""
    configure_logging(settings.log_level, settings.log_file)
    logger.info("Starting email MCP server.")

    http_client = httpx.AsyncClient(timeout=30.0)
    provider: EmailProvider
    if settings.email_provider == "demo":
        logger.info("Demo mode: using the in-memory mailbox.")
        provider = DemoProvider()
    else:
        token_store = TokenStore(
            settings.google_credentials_file, settings.google_token_file
        )
        provider = GmailProvider(GmailHttpClient(token_store, http_client))
    _Holder.resources = AppResources(provider=provider)

    try:
        yield
    finally:
        logger.info("Shutting down; closing HTTP client.")
        await http_client.aclose()
        _Holder.resources = None


mcp: FastMCP = FastMCP("email-mcp", lifespan=lifespan)

@mcp.tool
@log_tool
async def list_emails(
    unread_only: bool = False,
    sender: str | None = None,
    after: str | None = None,
    before: str | None = None,
    max_results: int = 20,
    page_token: str | None = None,
) -> EmailPage:
    """List messages from the mailbox, most recent first, with optional filters.

    Args:
        unread_only: If true, only return unread messages.
        sender: Only messages from this email address.
        after: Only messages on or after this date (YYYY-MM-DD).
        before: Only messages before this date (YYYY-MM-DD).
        max_results: Page size, 1-50 (values above 50 are capped).
        page_token: Token from a previous result's next_page_token, for the next page.

    Returns:
        A page of message summaries (id, from, subject, date, snippet, unread)
        plus next_page_token for pagination.
    """
    after_d = _parse_iso_date(after, "after")
    before_d = _parse_iso_date(before, "before")
    try:
        return await _provider().list_emails(
            unread_only=unread_only,
            sender=sender,
            after=after_d,
            before=before_d,
            max_results=max_results,
            page_token=page_token,
        )
    except ProviderError as exc:
        raise _tool_error(exc) from exc


@mcp.tool
@log_tool
async def read_email(message_id: str) -> EmailDetail:
    """Fetch the full content of one message, including its readable body.

    Args:
        message_id: The message id from a list_emails or search_emails result.

    Returns:
        Full message detail: headers, recipient lists, and the body as
        readable plain text (HTML is converted; long bodies are truncated).
    """
    try:
        return await _provider().read_email(message_id)
    except ProviderError as exc:
        raise _tool_error(exc) from exc


@mcp.tool
@log_tool
async def search_emails(
    query: str,
    max_results: int = 20,
    page_token: str | None = None,
) -> EmailPage:
    """Search the mailbox using Gmail search syntax.

    Supports the same operators as the Gmail search box, e.g.
    'from:sarah@x.com is:unread', 'subject:invoice newer_than:7d'.

    Args:
        query: A Gmail-syntax search string.
        max_results: Page size, 1-50 (values above 50 are capped).
        page_token: Token from a previous result's next_page_token.

    Returns:
        A page of matching message summaries plus next_page_token.
    """
    try:
        return await _provider().search_emails(
            query, max_results=max_results, page_token=page_token
        )
    except ProviderError as exc:
        raise _tool_error(exc) from exc


@mcp.tool
@log_tool
async def send_email(
    to: list[str],
    subject: str,
    body: str,
    cc: list[str] | None = None,
) -> SendResult:
    """Send a NEW email. Recipients are validated before sending.

    This actually sends. The agent must obtain explicit user confirmation
    before calling this tool.

    Args:
        to: One or more recipient email addresses.
        subject: The subject line.
        body: The plain-text body.
        cc: Optional Cc recipient addresses.

    Returns:
        The sent message's id and thread id.
    """
    try:
        return await _provider().send_email(to=to, subject=subject, body=body, cc=cc)
    except ProviderError as exc:
        raise _tool_error(exc) from exc


@mcp.tool
@log_tool
async def preview_reply(message_id: str, reply_all: bool = False) -> ReplyPreview:
    """Show who a reply would go to and its subject. Sends nothing.

    Args:
        message_id: The id of the message being replied to.
        reply_all: If true, include the other recipients of the original.
    """
    try:
        return await _provider().preview_reply(
            message_id=message_id, reply_all=reply_all
        )
    except ProviderError as exc:
        raise _tool_error(exc) from exc


@mcp.tool
@log_tool
async def reply_to_email(
    message_id: str,
    body: str,
    reply_all: bool = False,
) -> SendResult:
    """Reply to an existing message, staying within its thread.

    This actually sends. The agent must obtain explicit user confirmation
    before calling this tool.

    Args:
        message_id: The id of the message being replied to.
        body: The plain-text reply body.
        reply_all: If true, also Cc the other recipients of the original.

    Returns:
        The sent reply's id and thread id.
    """
    try:
        return await _provider().reply_to_email(
            message_id=message_id, body=body, reply_all=reply_all
        )
    except ProviderError as exc:
        raise _tool_error(exc) from exc

@mcp.tool
@log_tool
async def get_thread(thread_id: str) -> EmailThread:
    """Fetch every message in an email thread, oldest first.
 
    Use this to summarize or review a whole conversation. Get a thread_id
    from any message returned by list_emails, search_emails, or read_email,
    then call this to retrieve the full back-and-forth.
 
    Args:
        thread_id: The id of the thread to fetch.
    """
    try:
        return await _provider().get_thread(thread_id)
    except ProviderError as exc:
        raise _tool_error(exc) from exc
 

# -- helpers --

def _parse_iso_date(value: str | None, field: str):
    """Parse a YYYY-MM-DD string to a date, or raise a clean ToolError."""
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ToolError(f"Invalid {field} date {value!r}; use YYYY-MM-DD.") from exc


def _tool_error(exc: ProviderError) -> ToolError:
    """Translate a ProviderError into a ToolError, surfacing retry timing when known."""
    message = exc.user_message
    if isinstance(exc, RateLimitError) and exc.retry_after:
        message = f"{message} Try again in {exc.retry_after:.0f}s."
    return ToolError(message)


def main() -> None:
    """Entry point. Transport comes from settings (stdio default)."""
    if settings.mcp_transport == "http":
        mcp.run(transport="http", port=settings.mcp_http_port)
    else:
        mcp.run()  # stdio


if __name__ == "__main__":
    main()