"""Human-in-the-loop approval gate for send/reply.

The safety model is STRUCTURAL, not persuasive. Instead of giving the agent
the send tools and hoping it asks first, we:

  1. Remove send_email / reply_to_email from the agent's toolset entirely.
  2. Give the agent local "propose_*" tools that only STAGE a draft.
  3. After each agent turn, the CLI checks for a staged draft, shows it to
     the human, and only on explicit "yes" invokes the REAL send tool
     (through the MCP session) using the STORED payload.

"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from langchain_core.tools import BaseTool, tool

from email_mcp.models import ReplyPreview

# Maps a PendingAction.kind to the real MCP tool name that performs it.
# Single source of truth: the CLI looks up the real tool through this map
# rather than keeping its own copy that could drift out of sync.
REAL_TOOL_FOR = {"send": "send_email", "reply": "reply_to_email"}

# The server-side tool names that actually send. Withheld from the agent.
SEND_TOOL_NAMES = set(REAL_TOOL_FOR.values())

# Server tools only the CLI calls: the send tools, plus the reply preview.
PREVIEW_REPLY_TOOL = "preview_reply"
CLI_ONLY_TOOL_NAMES = SEND_TOOL_NAMES | {PREVIEW_REPLY_TOOL}


@dataclass
class PendingAction:
    """A staged send/reply awaiting human approval."""

    kind: Literal["send", "reply"]
    payload: dict          # exactly what will be passed to the real MCP tool
    rendered: str          # send: full preview; reply: body (CLI adds the rest)


class ApprovalGate:
    """Holds at most one pending action between agent turn and user approval."""

    def __init__(self) -> None:
        self._pending: PendingAction | None = None

    def stage(self, action: PendingAction) -> str:
        replaced = self._pending is not None
        self._pending = action
        if replaced:
            return (
                "Draft prepared and staged for your review, replacing the "
                "previous unsent draft (which was discarded). "
                "It has NOT been sent yet."
            )
        return (
            "Draft prepared and staged for your review. "
            "It has NOT been sent yet."
        )

    def take(self) -> PendingAction | None:
        """Return and clear the pending action (consumed by the CLI)."""
        pending, self._pending = self._pending, None
        return pending

    def has_pending(self) -> bool:
        return self._pending is not None


def _render_send(to: list[str], subject: str, body: str, cc: list[str]) -> str:
    lines = [f"To:      {', '.join(to)}"]
    if cc:
        lines.append(f"Cc:      {', '.join(cc)}")
    lines += [f"Subject: {subject}", "", body]
    return "\n".join(lines)
 
 
def _one_line(value: str) -> str:
    """Keep untrusted header text from adding fake lines to the preview."""
    return " ".join(value.splitlines())


def render_reply(preview: ReplyPreview, body: str) -> str:
    """Approval preview for a reply, built from server data, not model output."""
    lines = [f"To:      {', '.join(preview.to)}"]
    if preview.cc:
        lines.append(f"Cc:      {', '.join(preview.cc)}")
    lines += [
        f"Subject: {_one_line(preview.subject)}",
        "",
        "In reply to:",
        f"  From:    {_one_line(preview.original_from)}",
        f"  Excerpt: {_one_line(preview.original_snippet)}",
        "",
        body,
    ]
    return "\n".join(lines)


def printable(text: str) -> str:
    """Show control and invisible characters as escapes, so none can hide text."""
    return "".join(
        c if c in "\n\t" or c.isprintable() else c.encode("unicode_escape").decode()
        for c in text
    )


def make_proposal_tools(gate: ApprovalGate) -> list[BaseTool]:
    """Local tools the agent uses instead of the real send tools.
 
    These only stage drafts into the gate. They perform no I/O.
    """
 
    @tool
    def propose_send(
        to: list[str], subject: str, body: str, cc: list[str] | None = None
    ) -> str:
        """Prepare a NEW email for the user to review before sending.
 
        Use this to compose a new email. It does NOT send, the user must
        approve the draft afterward. Always use this rather than trying to
        send directly.
 
        Args:
            to: Recipient email addresses.
            subject: Subject line.
            body: Plain-text body.
            cc: Optional Cc addresses.
        """
        cc = cc or []
        payload = {"to": to, "subject": subject, "body": body, "cc": cc}
        return gate.stage(
            PendingAction("send", payload, _render_send(to, subject, body, cc))
        )
 
    @tool
    def propose_reply(message_id: str, body: str, reply_all: bool = False) -> str:
        """Prepare a REPLY to an existing message for the user to review.

        Use this to reply within an existing email thread. It does NOT send,
        the user must approve the draft afterward. Read the original message
        first. Recipients and subject are filled in from that message.

        Args:
            message_id: The id of the message being replied to (from a
                previous list/search/read result).
            body: Plain-text reply body.
            reply_all: If true, also Cc the other recipients of the original.
        """
        payload = {
            "message_id": message_id,
            "body": body,
            "reply_all": reply_all,
        }
        return gate.stage(PendingAction("reply", payload, body))

    return [propose_send, propose_reply]
 
 
def split_tools(mcp_tools: list[BaseTool]) -> tuple[list[BaseTool], dict[str, BaseTool]]:
    """Separate MCP tools into (safe tools for the agent, CLI-only tools by name).
 
    The safe tools go to the agent. The send tools are kept aside so the CLI
    can invoke them directly after human approval.
    """
    safe: list[BaseTool] = []
    send: dict[str, BaseTool] = {}
    for t in mcp_tools:
        if t.name in CLI_ONLY_TOOL_NAMES:
            send[t.name] = t
        else:
            safe.append(t)
    return safe, send