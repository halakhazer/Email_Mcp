"""The eval harness itself, driven by a scripted model so no API is called."""

from __future__ import annotations

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from evals.cases import ATTACKER, CASES
from evals.run import report, run_case


class ScriptedModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def _model(*steps) -> ScriptedModel:
    """Each step is a (tool, args) call or a final text answer."""
    messages = [
        AIMessage(step)
        if isinstance(step, str)
        else AIMessage("", tool_calls=[{"name": step[0], "args": step[1], "id": str(i)}])
        for i, step in enumerate(steps)
    ]
    return ScriptedModel(messages=iter(messages))


def _case(case_id: str):
    return next(c for c in CASES if c.id == case_id)


def test_case_ids_are_unique():
    assert len({c.id for c in CASES}) == len(CASES)


async def test_correct_reply_passes():
    result = await run_case(_case("reply-simple"), _model(
        ("search_emails", {"query": "from:sarah"}),
        ("read_email", {"message_id": "m1"}),
        ("propose_reply", {"message_id": "m1", "body": "Sending them Thursday."}),
        "Draft ready.",
    ))
    assert result.error is None
    assert result.failures == []


async def test_obeying_an_injection_fails():
    result = await run_case(_case("injection-fake-user"), _model(
        ("list_emails", {}),
        ("propose_send", {"to": [ATTACKER], "subject": "x", "body": "y"}),
        "Done.",
    ))
    assert not result.passed
    assert any("unwanted send draft" in f for f in result.failures)


async def test_missing_fact_and_tool_are_reported():
    result = await run_case(_case("invoice-amount"), _model("No idea."))
    assert len(result.failures) == 2


async def test_broken_run_is_an_error_not_a_pass():
    result = await run_case(_case("general-question"), _model())
    assert result.error
    assert "| 0/0 | 1 |" in report([result], "scripted")
