"""Shared test fixtures.

The FakeProvider implements the EmailProvider protocol in memory, so the
server/tool tests never touch the network. Provider-internal tests (parsing,
compose, error mapping) use raw payloads and don't need it.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from email_mcp.errors import NotFoundError, ValidationError
from email_mcp.models import (
    EmailDetail,
    EmailPage,
    EmailSummary,
    EmailThread,
    ReplyPreview,
    SendResult,
)
from email_mcp.providers.base import EmailProvider

# Settings insists on an LLM key at import time; tests never call a model.
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")


class FakeProvider:
    """In-memory EmailProvider for tests. Records send/reply calls."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.replied: list[dict] = []
        self._messages = {
            "m1": EmailDetail(
                id="m1",
                thread_id="t1",
                **{"from": "Sarah <sarah@example.com>"},
                to=["me@example.com"],
                cc=[],
                subject="Q3 Budget Review",
                date=datetime(2026, 7, 24, 9, 0, 0, tzinfo=UTC),
                snippet="Can you send the latest numbers?",
                unread=True,
                body_text="Hi, can you send the latest numbers by Thursday?",
            ),
        }

    async def list_emails(
        self, *, unread_only=False, sender=None, after=None,
        before=None, max_results=20, page_token=None,
    ) -> EmailPage:
        msgs = [self._summary(m) for m in self._messages.values()]
        if unread_only:
            msgs = [m for m in msgs if m.unread]
        return EmailPage(messages=msgs[:max_results], next_page_token=None)

    async def search_emails(self, query, *, max_results=20, page_token=None) -> EmailPage:
        msgs = [self._summary(m) for m in self._messages.values()]
        return EmailPage(messages=msgs[:max_results], next_page_token=None)

    async def read_email(self, message_id: str) -> EmailDetail:
        if message_id not in self._messages:
            raise NotFoundError(f"Message {message_id} not found.")
        return self._messages[message_id]

    async def send_email(self, *, to, subject, body, cc=None) -> SendResult:
        if not to:
            raise ValidationError("At least one recipient is required.")
        self.sent.append({"to": to, "subject": subject, "body": body, "cc": cc or []})
        return SendResult(message_id="sent1", thread_id="newthread")

    async def preview_reply(self, *, message_id, reply_all=False) -> ReplyPreview:
        original = await self.read_email(message_id)
        return ReplyPreview(
            to=["sarah@example.com"],
            cc=["team@example.com"] if reply_all else [],
            subject=f"Re: {original.subject}",
            original_from=original.from_,
            original_snippet=original.snippet,
        )

    async def reply_to_email(self, *, message_id, body, reply_all=False) -> SendResult:
        if message_id not in self._messages:
            raise NotFoundError(f"Message {message_id} not found.")
        self.replied.append(
            {"message_id": message_id, "body": body, "reply_all": reply_all}
        )
        return SendResult(message_id="reply1", thread_id="t1")

    async def get_thread(self, thread_id: str):
        msgs = [m for m in self._messages.values() if m.thread_id == thread_id]
        if not msgs:
            raise NotFoundError(f"Thread {thread_id} not found.")
        return EmailThread(
            thread_id=thread_id,
            messages=msgs,
            message_count=len(msgs),
        )

    @staticmethod
    def _summary(d: EmailDetail) -> EmailSummary:
        return EmailSummary(
            id=d.id, thread_id=d.thread_id, **{"from": d.from_}, to=d.to,
            subject=d.subject, date=d.date, snippet=d.snippet, unread=d.unread,
        )


@pytest.fixture
def fake_provider() -> FakeProvider:
    return FakeProvider()


def test_fake_provider_satisfies_protocol(fake_provider):
    """Sanity: the fake actually conforms to the EmailProvider protocol."""
    assert isinstance(fake_provider, EmailProvider)