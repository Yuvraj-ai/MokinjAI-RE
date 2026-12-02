"""OpenRouter reasoning_details: undo LangChain's string concatenation of repeated fields.

langchain-core merges streamed list items that share an `index` and concatenates their
string values. That is right for `text` but turns `format: "unknown"` (sent on every
chunk) into "unknownunknown...", and OpenRouter wants reasoning_details back unmodified.
"""

import pytest
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from app.services.agent_resilience import ReasoningDetailsRepair, repair_reasoning_details
from unit_tests.fakes import ScriptedChatModel


def _streamed(*texts, fmt="anthropic-claude-v1"):
    merged = None
    for t in texts:
        chunk = AIMessageChunk(
            content="",
            additional_kwargs={"reasoning_details": [
                {"type": "reasoning.text", "text": t, "format": fmt, "index": 0}
            ]},
        )
        merged = chunk if merged is None else merged + chunk
    return merged


def test_langchain_concatenates_the_repeated_format():
    details = _streamed("Let ", "me ", "think").additional_kwargs["reasoning_details"]
    assert details[0]["format"] == "anthropic-claude-v1" * 3


def test_repair_restores_repeated_fields_and_keeps_text():
    details = _streamed("Let ", "me ", "think", fmt="unknown").additional_kwargs["reasoning_details"]
    assert repair_reasoning_details(details) == [
        {"type": "reasoning.text", "text": "Let me think", "format": "unknown", "index": 0}
    ]


def test_repair_leaves_text_signature_and_data_alone():
    details = [
        {"type": "reasoning.text", "text": "abab", "signature": "xyxy", "format": "unknown", "index": 0},
        {"type": "reasoning.encrypted", "data": "QQQQ", "format": "openai-responses-v1", "index": 1},
    ]
    assert repair_reasoning_details(details) == details


def test_repair_collapses_a_repeated_id():
    details = [{"type": "reasoning.summary", "summary": "s", "id": "rs_1rs_1rs_1", "index": 0}]
    assert repair_reasoning_details(details)[0]["id"] == "rs_1"


def test_repair_does_not_touch_values_that_are_not_repeats():
    details = [{"type": "reasoning.text", "text": "t", "format": "google-gemini-v1", "index": 0}]
    assert repair_reasoning_details(details) == details


class _Recording(ScriptedChatModel):
    seen: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        type(self).seen.append(messages)
        return super()._generate(messages, stop, run_manager, **kwargs)


@pytest.mark.asyncio
async def test_middleware_repairs_history_before_the_model_sees_it():
    _Recording.seen = []
    broken = AIMessage(
        content="",
        additional_kwargs={"reasoning_details": [
            {"type": "reasoning.text", "text": "hm", "format": "unknown" * 4, "index": 0}
        ]},
    )
    agent = create_agent(
        _Recording(script=[AIMessage(content="ok")]), [], middleware=[ReasoningDetailsRepair()]
    )
    await agent.ainvoke({"messages": [HumanMessage("a"), broken, HumanMessage("b")]})
    sent = [m for m in _Recording.seen[0] if isinstance(m, AIMessage)][0]
    assert sent.additional_kwargs["reasoning_details"][0]["format"] == "unknown"
    # The stored history object is not mutated.
    assert broken.additional_kwargs["reasoning_details"][0]["format"] == "unknown" * 4


def test_only_openrouter_graphs_get_the_repair(monkeypatch):
    from types import SimpleNamespace

    from app.services import agent_runtime

    captured = {}

    def fake_create_agent(model, tools, **kwargs):
        captured.setdefault("middleware", []).append(kwargs["middleware"])
        return object()

    monkeypatch.setattr(agent_runtime, "create_agent", fake_create_agent)
    monkeypatch.setattr(agent_runtime, "build_chat_model", lambda *a, **k: object())
    monkeypatch.setattr(agent_runtime, "_system_prompt", lambda *a, **k: "")
    for provider in ("openrouter", "custom"):
        validated = SimpleNamespace(
            profile=SimpleNamespace(provider=provider), params={}, structured_schema=None
        )
        agent_runtime.build_graph(validated, SimpleNamespace(system_prompt="", name="A", id="a"), [], streaming=True)
    names = [[type(m).__name__ for m in stack] for stack in captured["middleware"]]
    assert "ReasoningDetailsRepair" in names[0]
    assert "ReasoningDetailsRepair" not in names[1]
