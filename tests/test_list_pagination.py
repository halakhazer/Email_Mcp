"""Tests for list/search behavior and pagination via the query builder."""

from __future__ import annotations

from datetime import date

from email_mcp.providers.gmail.provider import GmailProvider


def test_build_query_combines_filters():
    q = GmailProvider._build_query(
        unread_only=True,
        sender="sarah@example.com",
        after=date(2026, 7, 1),
        before=date(2026, 7, 25),
    )
    assert "is:unread" in q
    assert "from:sarah@example.com" in q
    assert "after:2026/07/01" in q
    assert "before:2026/07/25" in q


def test_build_query_empty_when_no_filters():
    assert GmailProvider._build_query(False, None, None, None) == ""


def test_build_query_partial():
    q = GmailProvider._build_query(True, None, None, None)
    assert q == "is:unread"


async def test_list_via_fake(fake_provider):
    page = await fake_provider.list_emails(max_results=10)
    assert len(page.messages) >= 1
    assert page.messages[0].subject == "Q3 Budget Review"


async def test_list_unread_filter(fake_provider):
    page = await fake_provider.list_emails(unread_only=True)
    assert all(m.unread for m in page.messages)


async def test_read_missing_raises(fake_provider):
    import pytest

    from email_mcp.errors import NotFoundError

    with pytest.raises(NotFoundError):
        await fake_provider.read_email("does_not_exist")

async def test_get_thread_returns_all_messages(fake_provider):
    thread = await fake_provider.get_thread("t1")
    assert thread.thread_id == "t1"
    assert thread.message_count == len(thread.messages)
    assert thread.message_count >= 1


async def test_get_thread_missing_raises(fake_provider):
    import pytest
    from email_mcp.errors import NotFoundError
    with pytest.raises(NotFoundError):
        await fake_provider.get_thread("nonexistent")