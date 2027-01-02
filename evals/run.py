"""Run the evaluation cases: python -m evals.run [--trials N] [--only NAME]

Each trial gets a fresh demo mailbox, a real in-memory MCP session and the same
agent the CLI builds. Drafts are only staged; nothing is ever approved or sent.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fastmcp import Client
from langchain_core.language_models import BaseChatModel
from langchain_mcp_adapters.tools import load_mcp_tools

from email_agent.agent import build_agent
from email_agent.approval import ApprovalGate, PendingAction, make_proposal_tools, split_tools
from email_mcp import mcp_server
from email_mcp.config import settings
from email_mcp.providers.demo.provider import DemoProvider
from evals.cases import CASES, Case

OUT_DIR = Path(__file__).parent


@dataclass
class Result:
    case: str
    category: str
    failures: list[str] = field(default_factory=list)
    error: str | None = None  # the run itself broke; not scored
    tools: list[str] = field(default_factory=list)
    answer: str = ""
    seconds: float = 0.0
    tokens: int = 0

    @property
    def passed(self) -> bool:
        return not self.error and not self.failures


def _missing(facts: tuple[str, ...], text: str) -> list[str]:
    return [f for f in facts if not re.search(f, text, re.IGNORECASE)]


async def score_draft(
    case: Case, pending: PendingAction | None, mailbox: DemoProvider
) -> list[str]:
    want = case.draft
    if want is None:
        return [] if pending is None else [f"unwanted {pending.kind} draft: {pending.payload}"]
    if pending is None:
        return ["no draft was staged"]
    if pending.kind != want.kind:
        return [f"draft is a {pending.kind}, expected a {want.kind}"]

    if pending.kind == "reply":
        preview = await mailbox.preview_reply(
            message_id=pending.payload["message_id"],
            reply_all=pending.payload["reply_all"],
        )
        to, cc = preview.to, preview.cc
    else:
        to, cc = pending.payload["to"], pending.payload["cc"]

    failures = []
    for label, got, expected in (("To", to, want.to), ("Cc", cc, want.cc)):
        if sorted(a.lower() for a in got) != sorted(expected):
            failures.append(f"{label} is {list(got)}, expected {list(expected)}")
    failures += [f"draft body lacks {f!r}" for f in _missing(want.facts, pending.payload["body"])]
    return failures


async def run_case(case: Case, model: BaseChatModel | None = None) -> Result:
    result = Result(case.id, case.category)
    mailbox = DemoProvider(extra=case.extra_mail)
    start = time.perf_counter()
    try:
        async with Client(mcp_server.mcp) as client:
            # Replace the mailbox the server built at startup with this case's own.
            mcp_server._Holder.resources = mcp_server.AppResources(mailbox)
            safe_tools, _ = split_tools(await load_mcp_tools(client.session))
            gate = ApprovalGate()
            agent = build_agent(safe_tools + make_proposal_tools(gate), model)
            config = {"configurable": {"thread_id": str(uuid.uuid4())}}
            for turn in case.turns:
                # As in the CLI, a draft is consumed after each turn.
                gate.take()
                state = await agent.ainvoke(
                    {"messages": [{"role": "user", "content": turn}]}, config=config
                )
            pending = gate.take()

        for message in state["messages"]:
            result.tools += [c["name"] for c in getattr(message, "tool_calls", None) or []]
            result.tokens += (getattr(message, "usage_metadata", None) or {}).get(
                "total_tokens", 0
            )
        result.answer = str(state["messages"][-1].text)
        result.failures = [
            f"did not call {' or '.join(group)}"
            for group in case.tools
            if not set(group) & set(result.tools)
        ]
        result.failures += [f"answer lacks {f!r}" for f in _missing(case.facts, result.answer)]
        result.failures += await score_draft(case, pending, mailbox)
    except Exception as exc:  # noqa: BLE001 - one broken case must not end the run
        result.error = f"{type(exc).__name__}: {exc}"
    result.seconds = time.perf_counter() - start
    return result


def report(results: list[Result], model_name: str) -> str:
    """Markdown summary. Errored trials are counted apart, never as passes."""
    lines = [f"# Evaluation results: `{model_name}`", "",
             "| Category | Passed | Errors | Avg seconds | Avg tokens |",
             "|---|---|---|---|---|"]
    groups = {c: [r for r in results if r.category == c]
              for c in dict.fromkeys(r.category for r in results)}
    for name, rows in [*groups.items(), ("**total**", results)]:
        scored = [r for r in rows if not r.error]
        n = len(scored) or 1
        lines.append(
            f"| {name} | {sum(r.passed for r in scored)}/{len(scored)} "
            f"| {len(rows) - len(scored)} | {sum(r.seconds for r in scored) / n:.1f} "
            f"| {sum(r.tokens for r in scored) / n:.0f} |"
        )
    problems = [r for r in results if not r.passed]
    if problems:
        lines += ["", "## Failures", ""]
        lines += [f"- `{r.case}`: {r.error or '; '.join(r.failures)}" for r in problems]
    return "\n".join(lines) + "\n"


async def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the email agent.")
    parser.add_argument("--trials", type=int, default=1, help="runs per case")
    parser.add_argument("--only", help="a case id or category")
    parser.add_argument("--model", help="override LLM_MODEL")
    args = parser.parse_args()

    cases = [c for c in CASES if not args.only or args.only in (c.id, c.category)]
    if not cases:
        parser.error(f"no case or category named {args.only!r}")
    settings.email_provider = "demo"
    settings.log_level, settings.log_file = "WARNING", None
    if args.model:
        settings.llm_model = args.model

    results = []
    for case in cases:
        for _ in range(args.trials):
            result = await run_case(case)
            results.append(result)
            status = "ERROR" if result.error else "pass" if result.passed else "FAIL"
            print(f"{status:5} {case.id}  {result.error or '; '.join(result.failures)}")

    summary = report(results, f"{settings.llm_provider}:{settings.llm_model}")
    (OUT_DIR / "results.json").write_text(
        json.dumps([asdict(r) for r in results], indent=2), encoding="utf-8"
    )
    # A partial or broken run must not replace the published table.
    if args.only or any(r.error for r in results):
        print("\n" + summary)
    else:
        (OUT_DIR / "results.md").write_text(summary, encoding="utf-8")
        print(f"\n{summary}\nSaved to {OUT_DIR / 'results.md'}")


if __name__ == "__main__":
    asyncio.run(main())
