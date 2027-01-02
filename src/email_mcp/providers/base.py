"""
The provider interface every email backend implements.

This Protocol is the seam between the MCP tools and any specific provider.
GmailProvider satisfies it structurally. Adding Microsoft Graph later means
writing a GraphProvider with these same methods; nothing above this
layer changes.
"""

from __future__ import annotations

from datetime import date
from typing import Protocol, runtime_checkable

from email_mcp.models import (
    EmailDetail,
    EmailPage,
    EmailThread,
    ReplyPreview,
    SendResult,
)


@runtime_checkable
class EmailProvider(Protocol):
    """Read and send operations over a single mailbox."""

    async def list_emails(
        self,
        *,
        unread_only: bool = False,
        sender: str | None = None,
        after: date | None = None,
        before: date | None = None,
        max_results: int = 20,
        page_token: str | None = None,
    ) -> EmailPage:
        """List messages with optional filters; one page of summaries."""
        ...

    async def read_email(self, message_id: str) -> EmailDetail:
        """Fetch one message's full detail, including a readable body."""
        ...

    async def search_emails(
        self,
        query: str,
        *,
        max_results: int = 20,
        page_token: str | None = None,
    ) -> EmailPage:
        """Free-text/provider-syntax search; one page of summaries."""
        ...

    async def send_email(
        self,
        *,
        to: list[str],
        subject: str,
        body: str,
        cc: list[str] | None = None,
    ) -> SendResult:
        """Send a new message; return the sent id and thread id."""
        ...

    async def get_thread(self, thread_id: str) -> EmailThread:
        """Fetch every message in a thread, oldest first."""
        ...

    async def preview_reply(
        self, *, message_id: str, reply_all: bool = False
    ) -> ReplyPreview:
        """Recipients and subject a reply would use; sends nothing."""
        ...

    async def reply_to_email(
        self,
        *,
        message_id: str,
        body: str,
        reply_all: bool = False,
    ) -> SendResult:
        """Reply within the original thread; return the sent id and thread id."""
        ...