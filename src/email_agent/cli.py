"""Interactive chat loop for the email agent.

Wires together:
  * one persistent MCP session (via mcp_client.open_session),
  * the agent over the SAFE toolset,
  * the approval gate: after each turn, if a draft was staged, show it and
    require an explicit "yes" before invoking the REAL send tool through the
    MCP session with the STORED payload.
"""

from __future__ import annotations

import asyncio
import uuid

from email_agent.agent import build_agent
from email_agent.approval import (
    ApprovalGate,
    make_proposal_tools,
    split_tools,
)
from email_agent.mcp_client import open_session

_REAL_TOOL_FOR = {"send": "send_email", "reply": "reply_to_email"}


async def _handle_pending(gate: ApprovalGate, send_tools: dict) -> None:
    """If a draft is staged, show it and send only on explicit approval."""
    pending = gate.take()
    if pending is None:
        return

    print("\n" + "-" * 60)
    print("DRAFT: not sent yet:")
    print("-" * 60)
    print(pending.rendered)
    print("-" * 60)

    answer = input("Send this? [y/N] ").strip().lower()
    if answer.lower() != "y":
        print("Discarded. Nothing was sent.\n")
        return

    tool_name = _REAL_TOOL_FOR[pending.kind]
    real_tool = send_tools.get(tool_name)
    if real_tool is None:
        print(f"(error) send tool {tool_name!r} unavailable; nothing sent.\n")
        return

    try:
        # Invoke the REAL MCP tool directly with the payload the user just
        # approved, not anything the model produced afterward.
        result = await real_tool.ainvoke(pending.payload)
        print(f"Sent. {result}\n")
    except Exception as exc:  
        print(f"(error) send failed: {exc}\n")


async def chat() -> None:
    async with open_session() as (_session, mcp_tools):
        safe_tools, send_tools = split_tools(mcp_tools)
        gate = ApprovalGate()
        agent = build_agent(safe_tools + make_proposal_tools(gate))

        config = {"configurable": {"thread_id": str(uuid.uuid4())}}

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
            except Exception as exc:
                print(f"\n(agent error) {exc}\n")
                continue

            await _handle_pending(gate, send_tools)


def main() -> None:
    asyncio.run(chat())


if __name__ == "__main__":
    main()