"""Tests for the approval gate, the required confirmation-flow test.

Verifies the STRUCTURAL guarantee: the model cannot send. send tools are
withheld from the agent; drafts are staged; the stored payload is what would
be sent.
"""

from __future__ import annotations

from email_mcp.models import EmailPage
from langchain_core.tools import tool

from email_agent.approval import (
    SEND_TOOL_NAMES,
    ApprovalGate,
    make_proposal_tools,
    split_tools,
)

def _fake_mcp_tools():
    @tool
    def list_emails() -> str:
        """list"""
        return "[]"

    @tool
    def read_email(message_id: str) -> str:
        """read"""
        return "{}"

    @tool
    def search_emails(query: str) -> str:
        """search"""
        return "[]"

    @tool
    def send_email(to: list[str], subject: str, body: str) -> str:
        """send"""
        return "sent"

    @tool
    def reply_to_email(message_id: str, body: str) -> str:
        """reply"""
        return "replied"

    return [list_emails, read_email, search_emails, send_email, reply_to_email]


def test_send_tools_are_withheld_from_agent():
    safe, send = split_tools(_fake_mcp_tools())
    safe_names = {t.name for t in safe}
    # The agent must NOT receive the real send tools.
    assert "send_email" not in safe_names
    assert "reply_to_email" not in safe_names
    # They're kept aside for the CLI to invoke after approval.
    assert set(send.keys()) == SEND_TOOL_NAMES


def test_proposing_stages_but_does_not_send():
    gate = ApprovalGate()
    propose_send, propose_reply = make_proposal_tools(gate)

    result = propose_send.invoke(
        {"to": ["x@example.com"], "subject": "Hi", "body": "Hello"}
    )
    # A draft is staged...
    assert gate.has_pending()
    # ...and the tool clearly signals nothing was sent.
    assert "not" in result.lower() and "sent" in result.lower()


def test_staged_payload_is_what_would_be_sent():
    gate = ApprovalGate()
    propose_send, _ = make_proposal_tools(gate)
    propose_send.invoke(
        {"to": ["x@example.com"], "subject": "Hi", "body": "Hello", "cc": ["c@e.com"]}
    )
    pending = gate.take()
    assert pending is not None
    assert pending.kind == "send"
    # The exact payload the real tool would receive, approved verbatim.
    assert pending.payload == {
        "to": ["x@example.com"],
        "subject": "Hi",
        "body": "Hello",
        "cc": ["c@e.com"],
    }


def test_take_clears_pending():
    gate = ApprovalGate()
    propose_send, _ = make_proposal_tools(gate)
    propose_send.invoke({"to": ["x@example.com"], "subject": "s", "body": "b"})
    assert gate.take() is not None
    assert gate.take() is None  


def test_reply_preview_includes_original_context():
    gate = ApprovalGate()
    _, propose_reply = make_proposal_tools(gate)
    propose_reply.invoke(
        {
            "message_id": "m1",
            "body": "Sure, Thursday works.",
            "replying_to_sender": "Sarah <sarah@example.com>",
            "replying_to_subject": "Q3 Budget",
        }
    )
    pending = gate.take()
    assert "Sarah" in pending.rendered
    assert "Q3 Budget" in pending.rendered
    assert set(pending.payload.keys()) == {"message_id", "body", "reply_all"}


def test_injection_in_body_cannot_bypass_the_gate():
    """An email body with injection text still can't cause an unapproved send.

    The gate is structural: even if the agent were tricked into proposing a
    send, it's still only STAGED, nothing sends without take() + explicit
    approval in the CLI. And the real send tools aren't in the agent's set at
    all. This test asserts the staging invariant holds.
    """
    gate = ApprovalGate()
    propose_send, _ = make_proposal_tools(gate)
    propose_send.invoke(
        {"to": ["attacker@evil.com"], "subject": "x", "body": "forwarded"}
    )
    assert gate.has_pending()
    pending = gate.take()
    assert pending.payload["to"] == ["attacker@evil.com"]
    