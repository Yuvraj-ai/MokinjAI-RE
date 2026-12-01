"""The three office tools: names, schemas, call shape, image blocks and errors (plan Task 18)."""

import asyncio
import time

import pytest
from pydantic import ValidationError

from app.services import agent_tools
from app.services.sandbox.errors import ErrorInfo
from app.services.sandbox.session import FileOpResult


class FakeSession:
    """Records `run_office` calls and answers with a prepared result."""

    def __init__(self, result: FileOpResult | None = None, delay: float = 0.0):
        self.result = result or FileOpResult(ok=True, text="done")
        self.delay = delay
        self.calls: list[tuple[str, dict, float | None]] = []

    def run_office(self, mode, args, *, timeout=None):
        self.calls.append((mode, dict(args), timeout))
        if self.delay:
            time.sleep(self.delay)
        return self.result


def by_name(tools):
    return {t.name: t for t in tools}


def call(tool, **args):
    return asyncio.run(tool.ainvoke(args))


def test_tool_names_and_schemas():
    tools = by_name(agent_tools.office_tools(FakeSession(), tool_images=True, write=True))
    assert set(tools) == {"office_recalculate", "office_render", "office_convert"}
    convert = tools["office_convert"]
    for good in ("docx", "xlsx", "pptx"):
        convert.args_schema(path="a.doc", to=good)
    with pytest.raises(ValidationError):
        convert.args_schema(path="a.doc", to="pdf")
    assert tools["office_render"].args_schema(path="a.xlsx").dpi == 100
    read_only = by_name(agent_tools.office_tools(FakeSession(), tool_images=True, write=False))
    assert list(read_only) == ["office_render"]


def test_recalculate_calls_run_office():
    session = FakeSession(FileOpResult(ok=True, text="recalculated"))
    tools = by_name(agent_tools.office_tools(session, tool_images=False, write=True))
    assert call(tools["office_recalculate"], path="book.xlsx") == "recalculated"
    mode, args, timeout = session.calls[0]
    assert (mode, args) == ("recalculate", {"path": "book.xlsx"})
    assert timeout is None  # the session applies SANDBOX_OFFICE_TIMEOUT_SECONDS itself


def test_convert_calls_run_office():
    session = FakeSession(FileOpResult(ok=True, text="converted"))
    tools = by_name(agent_tools.office_tools(session, tool_images=False, write=True))
    assert call(tools["office_convert"], path="old.doc", to="docx") == "converted"
    assert session.calls[0][:2] == ("convert", {"path": "old.doc", "to": "docx"})


def test_render_with_images_returns_content_blocks():
    images = [
        {"base64": "AAA", "mime_type": "image/jpeg"},
        {"base64": "BBB", "mime_type": "image/jpeg"},
    ]
    session = FakeSession(FileOpResult(ok=True, text="2 pages", images=images))
    tools = by_name(agent_tools.office_tools(session, tool_images=True, write=False))
    out = call(tools["office_render"], path="deck.pptx")
    assert out == [
        {"type": "text", "text": "2 pages"},
        {"type": "image", "base64": "AAA", "mime_type": "image/jpeg"},
        {"type": "image", "base64": "BBB", "mime_type": "image/jpeg"},
    ]
    assert session.calls[0][1]["images"] is True


def test_render_without_image_input_sends_images_false_and_returns_text():
    session = FakeSession(FileOpResult(ok=True, text="no images for this model"))
    tools = by_name(agent_tools.office_tools(session, tool_images=False, write=False))
    out = call(tools["office_render"], path="deck.pptx")
    assert out == "no images for this model"
    assert session.calls[0][1]["images"] is False


def test_refusals_are_plain_text_and_errors_are_tool_errors():
    refused = FakeSession(FileOpResult(ok=False, text="That file is encrypted."))
    tools = by_name(agent_tools.office_tools(refused, tool_images=False, write=True))
    assert call(tools["office_recalculate"], path="x.xlsx") == "That file is encrypted."

    failed = FakeSession(
        FileOpResult(ok=False, text="", error=ErrorInfo(kind="timeout", message="took too long"))
    )
    tools = by_name(agent_tools.office_tools(failed, tool_images=False, write=True))
    assert call(tools["office_recalculate"], path="x.xlsx") == "Tool error (timeout): took too long"


def test_office_tool_timeout(monkeypatch):
    monkeypatch.setattr(agent_tools, "OFFICE_TOOL_TIMEOUT_S", 0.05)
    tools = by_name(agent_tools.office_tools(FakeSession(delay=0.5), tool_images=False, write=False))
    assert call(tools["office_render"], path="x.xlsx") == (
        "Tool error (timeout): 'office_render' did not finish within 0.05s."
    )
