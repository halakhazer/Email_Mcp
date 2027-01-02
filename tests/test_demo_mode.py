"""Demo mode: the fictional mailbox, and the real stdio path on top of it."""

from __future__ import annotations

from pathlib import Path

import pytest

from email_agent.approval import split_tools
from email_agent.mcp_client import open_session
from email_mcp.config import settings
from email_mcp.providers.base import EmailProvider
from email_mcp.providers.demo.provider import DemoProvider


def test_satisfies_protocol():
    assert isinstance(DemoProvider(), EmailProvider)


@pytest.mark.parametrize(
    ("query", "ids"),
    [
        ("from:sarah is:unread", ["m1"]),
        ("is:unread newer_than:2d", ["m1", "m6", "m4"]),
        ("subject:launch from:priya", ["m4"]),
        ("ramen", ["m7"]),
        ("from:nobody", []),
    ],
)
async def test_search(query, ids):
    page = await DemoProvider().search_emails(query)
    assert [m.id for m in page.messages] == ids


async def test_pagination_visits_every_message_once():
    demo, seen, token = DemoProvider(), [], None
    while True:
        page = await demo.list_emails(max_results=3, page_token=token)
        seen += [m.id for m in page.messages]
        token = page.next_page_token
        if not token:
            break
    assert sorted(seen) == ["m1", "m2", "m3", "m4", "m5", "m6", "m7"]


async def test_reply_all_is_recorded_in_the_thread():
    demo = DemoProvider()
    await demo.reply_to_email(message_id="m4", body="Done.", reply_all=True)
    assert demo.sent[0].to == ["priya@example.com"]
    assert demo.sent[0].cc == ["omar@example.com"]
    assert (await demo.get_thread("t2")).messages[-1].body_text == "Done."


async def test_server_subprocess_serves_demo_mailbox(monkeypatch):
    """The provider choice must reach the server process the agent spawns."""
    monkeypatch.setattr(settings, "email_provider", "demo")
    monkeypatch.setattr(settings, "mcp_transport", "stdio")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[1] / "src"))
    async with open_session() as (_session, tools):
        agent_tools, _cli_tools = split_tools(tools)
        read = next(t for t in agent_tools if t.name == "read_email")
        result = await read.ainvoke({"message_id": "m1"})
    assert "Q3 budget numbers" in str(result)
