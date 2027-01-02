"""Interactive chat loop for the email agent.

Wires together:
  * one persistent MCP session (via mcp_client.open_session),
  * the agent over the SAFE toolset,
  * the approval gate: after each turn, if a draft was staged, show it and
    require an explicit "yes" before invoking the REAL send tool through the
    MCP session with the STORED payload.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from email_agent.agent import build_agent
from email_agent.approval import (
    PREVIEW_REPLY_TOOL,
    REAL_TOOL_FOR,
    ApprovalGate,
    PendingAction,
    make_proposal_tools,
    printable,
    render_reply,
    split_tools,
)
from email_agent.mcp_client import open_session
from email_mcp.config import settings
from email_mcp.models import ReplyPreview


async def _render(pending: PendingAction, cli_tools: dict) -> str:
    """The preview to approve. For replies, ask the server who will get it."""
    if pending.kind != "reply":
        return pending.rendered
    result = await cli_tools[PREVIEW_REPLY_TOOL].ainvoke(
        {k: pending.payload[k] for k in ("message_id", "reply_all")}
    )
    # The MCP adapter returns either a string or a list of text blocks.
    if not isinstance(result, str):
        result = "".join(block["text"] for block in result)
    return render_reply(ReplyPreview.model_validate_json(result), pending.payload["body"])


async def _handle_pending(gate: ApprovalGate, send_tools: dict) -> None:
    """If a draft is staged, show it and send only on explicit approval."""
    pending = gate.take()
    if pending is None:
        return

    try:
        rendered = await _render(pending, send_tools)
    except Exception as exc:  # noqa: BLE001 - no preview means no send
        print(f"(error) could not preview the draft, nothing sent: {exc}\n")
        return

    print("\n" + "-" * 60)
    print("DRAFT: not sent yet:")
    print("-" * 60)
    print(printable(rendered))
    print("-" * 60)

    answer = input("Send this? [y/N] ").strip().lower()
    if answer.lower() != "y":
        print("Discarded. Nothing was sent.\n")
        return

    tool_name = REAL_TOOL_FOR[pending.kind]
    real_tool = send_tools.get(tool_name)
    if real_tool is None:
        print(f"(error) send tool {tool_name!r} unavailable; nothing sent.\n")
        return

    try:
        # Invoke the REAL MCP tool directly with the payload the user just
        # approved, not anything the model produced afterward.
        result = await real_tool.ainvoke(pending.payload)
        print(f"Sent. {result}\n")
    except Exception as exc:  # noqa: BLE001 - report and keep chatting
        print(f"(error) send failed: {exc}\n")


async def chat() -> None:
    async with open_session() as (_session, mcp_tools):
        safe_tools, send_tools = split_tools(mcp_tools)
        gate = ApprovalGate()
        agent = build_agent(safe_tools + make_proposal_tools(gate))

        config = {"configurable": {"thread_id": str(uuid.uuid4())}}

        if settings.email_provider == "demo":
            print("DEMO MODE: fictional mailbox, nothing is really sent.")
        print("Email assistant ready. Type 'q','quit' or 'exit' to leave.\n")
        while True:
            try:
                user = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not user:
                continue
            if user.lower() in {"q", "exit", "quit"}:
                break

            try:
                result = await agent.ainvoke(
                    {"messages": [{"role": "user", "content": user}]},
                    config=config,
                )
                reply = result["messages"][-1].content
                print(f"\nAgent: {reply}\n")
            except Exception as exc:  # noqa: BLE001 - keep the chat loop alive
                print(f"\n(agent error) {exc}\n")
                continue

            await _handle_pending(gate, send_tools)


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with your email.")
    parser.add_argument(
        "--demo", action="store_true", help="use a fictional mailbox (no Google setup)"
    )
    if parser.parse_args().demo:
        if settings.mcp_transport == "http":
            parser.error(
                "--demo needs the stdio transport; for HTTP, start the server "
                "with EMAIL_PROVIDER=demo"
            )
        settings.email_provider = "demo"
    asyncio.run(chat())


if __name__ == "__main__":
    main()