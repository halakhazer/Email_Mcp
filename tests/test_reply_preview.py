"""The reply approval preview must show who will really receive the reply."""

from __future__ import annotations

import pytest
from fastmcp import Client
from langchain_mcp_adapters.tools import load_mcp_tools

from email_agent import cli
from email_agent.approval import ApprovalGate, make_proposal_tools, split_tools
from email_mcp import mcp_server
from email_mcp.providers.gmail import compose
from email_mcp.providers.gmail.provider import GmailProvider


class _StubHttp:
    """Just enough of GmailHttpClient for replying."""

    def __init__(self) -> None:
        self.posted: list[dict] = []

    async def get(self, path, params=None):
        if path == "/profile":
            return {"emailAddress": "me@example.com"}
        headers = {
            "From": "Sarah <sarah@example.com>",
            "To": "Me@Example.com, bob@example.com",
            "Cc": "team@example.com",
            "Subject": "Budget",
        }
        return {
            "threadId": "t1",
            "snippet": "Numbers?",
            "payload": {"headers": [{"name": k, "value": v} for k, v in headers.items()]},
        }

    async def post(self, path, json=None):
        self.posted.append(json)
        return {"id": "sent1", "threadId": "t1"}


async def test_preview_matches_what_reply_all_sends(monkeypatch):
    provider = GmailProvider(_StubHttp())
    preview = await provider.preview_reply(message_id="m1", reply_all=True)
    assert preview.to == ["sarah@example.com"]
    assert preview.cc == ["bob@example.com", "team@example.com"]
    assert not provider._http.posted  # previewing sends nothing

    sent: dict = {}
    real_build = compose.build_reply

    def spy(**kwargs):
        sent.update(kwargs)
        return real_build(**kwargs)

    monkeypatch.setattr(compose, "build_reply", spy)
    await provider.reply_to_email(message_id="m1", body="ok", reply_all=True)
    assert compose.reply_recipients(
        sent["original_headers"], reply_all=True, self_address=sent["self_address"]
    ) == (preview.to, preview.cc)


@pytest.mark.parametrize(("answer", "expected_sends"), [("y", 1), ("n", 0)])
async def test_cli_shows_recipients_before_sending(
    monkeypatch, capsys, fake_provider, answer, expected_sends
):
    """End to end through a real MCP session, with an in-memory mailbox."""
    async with Client(mcp_server.mcp) as client:
        monkeypatch.setattr(
            mcp_server._Holder, "resources", mcp_server.AppResources(fake_provider)
        )
        agent_tools, cli_tools = split_tools(await load_mcp_tools(client.session))
        assert "preview_reply" not in {t.name for t in agent_tools}

        gate = ApprovalGate()
        _, propose_reply = make_proposal_tools(gate)
        propose_reply.invoke(
            {"message_id": "m1", "body": "Thursday\\x1b[2K", "reply_all": True}
        )
        monkeypatch.setattr("builtins.input", lambda _prompt: answer)
        await cli._handle_pending(gate, cli_tools)

    shown = capsys.readouterr().out
    assert "To:      sarah@example.com" in shown
    assert "Cc:      team@example.com" in shown
    assert "\\x1b" in shown and "\x1b" not in shown
    assert len(fake_provider.replied) == expected_sends


async def test_cli_sends_nothing_if_preview_fails(capsys):
    gate = ApprovalGate()
    _, propose_reply = make_proposal_tools(gate)
    propose_reply.invoke({"message_id": "m1", "body": "hi"})
    await cli._handle_pending(gate, {})
    assert "nothing sent" in capsys.readouterr().out
