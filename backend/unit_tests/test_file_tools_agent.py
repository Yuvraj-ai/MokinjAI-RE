"""Host-side file tools: wrappers, image blocks and the Python tool modes (plan Task 13)."""

import asyncio
import json

import pytest
from langchain_core.messages import ToolMessage

from app.services import agent_tools, model_inputs
from app.services.sandbox.errors import ErrorInfo
from app.services.sandbox.session import FileOpResult
from unit_tests.file_tools_helpers import LEGACY_PYTHON_DESCRIPTION, legacy_python_description


class FakeSession:
    """Records `execute_fileop` calls and answers from a script."""

    def __init__(self, result: FileOpResult | None = None):
        self.result = result or FileOpResult(ok=True, text="hello")
        self.calls: list[tuple[str, dict, float | None]] = []

    def execute_fileop(self, op, args=None, timeout=None):
        self.calls.append((op, dict(args or {}), timeout))
        return self.result


def by_name(tools):
    return {t.name: t for t in tools}


def call(tool, **args):
    return asyncio.run(tool.ainvoke(args))


# -- model_inputs ---------------------------------------------------------- #


def test_model_accepts_tool_images_matrix(monkeypatch):
    accepts = model_inputs.model_accepts_tool_images
    assert accepts(["text", "image"], {"image_tool_message": True}) is True
    assert accepts(["text", "image"], {"image_tool_message": False}) is False
    assert accepts(["text"], {"image_tool_message": True}) is False
    assert accepts(["text", "image"], None) is False

    monkeypatch.setattr("app.services.model_profiles.lookup_profile", lambda provider, model_id: {})

    class Profile:
        provider = "custom"
        model_id = "x"
        input_modalities = ["text", "image"]

    assert model_inputs.tool_images_enabled(Profile()) is False


# -- tool shapes ----------------------------------------------------------- #


def test_read_tools_have_the_design_names_and_defaults():
    tools = by_name(agent_tools.file_read_tools(FakeSession(), tool_images=False))
    assert list(tools) == ["inspect_file", "list_files", "find_files", "grep_files", "read_file"]
    read = tools["read_file"].args_schema.model_json_schema()["properties"]
    assert read["offset"]["default"] == 1
    assert read["limit"]["default"] == 200
    assert "as" in read and read["as"]["default"] == "auto"
    listing = tools["list_files"].args_schema.model_json_schema()["properties"]
    assert (listing["path"]["default"], listing["recursive"]["default"]) == (".", False)
    assert (listing["limit"]["default"], listing["offset"]["default"]) == (200, 0)
    grep = tools["grep_files"].args_schema.model_json_schema()["properties"]
    assert grep["output"]["default"] == "files"


def test_write_tools_names():
    tools = by_name(agent_tools.file_write_tools(FakeSession()))
    assert list(tools) == ["write_file", "edit_file"]
    props = tools["write_file"].args_schema.model_json_schema()["properties"]
    assert props["overwrite"]["default"] is False


# -- wrappers -------------------------------------------------------------- #


def test_wrapper_passes_args_and_returns_text():
    session = FakeSession()
    tools = by_name(agent_tools.file_read_tools(session, tool_images=False))
    out = call(tools["read_file"], path="a.txt")
    assert out == "hello"
    op, args, timeout = session.calls[-1]
    assert op == "read" and args["path"] == "a.txt" and timeout == 30.0
    assert args["offset"] == 1 and args["limit"] == 200 and args["as"] == "auto"
    call(tools["grep_files"], pattern="x", path=".")
    op, args, timeout = session.calls[-1]
    assert op == "grep" and timeout == 10.0 and args["output"] == "files"


def test_guard_failure_is_returned_not_raised():
    text = "file changed since read; read it again..."
    session = FakeSession(FileOpResult(ok=False, text=text))
    tools = by_name(agent_tools.file_write_tools(session))
    assert call(tools["edit_file"], path="a.txt", old_string="a", new_string="b") == text


def test_edit_and_write_ops_and_args():
    session = FakeSession()
    tools = by_name(agent_tools.file_write_tools(session))
    call(tools["write_file"], path="n.txt", content="c")
    assert session.calls[-1][0:2] == ("write", {"path": "n.txt", "content": "c", "overwrite": False})
    call(tools["edit_file"], path="n.txt", old_string="a", new_string="b")
    assert session.calls[-1][0] == "edit"
    assert session.calls[-1][1]["replace_all"] is False


def test_sandbox_error_becomes_tool_error_text():
    session = FakeSession(FileOpResult(ok=False, text="", error=ErrorInfo("container_error", "gone")))
    tools = by_name(agent_tools.file_read_tools(session, tool_images=False))
    assert call(tools["read_file"], path="a") == "Tool error (container_error): gone"


def test_grep_timeout_text():
    session = FakeSession(FileOpResult(ok=False, text="", error=ErrorInfo("timeout", "deadline")))
    tools = by_name(agent_tools.file_read_tools(session, tool_images=False))
    out = call(tools["grep_files"], pattern="(a+)+", path=".")
    assert "the search took too long" in out and "literal=true" in out


# -- images ---------------------------------------------------------------- #

IMAGE_RESULT = FileOpResult(
    ok=True, text="META", images=[{"mime_type": "image/jpeg", "base64": "QUJD"}]
)


def test_image_block_when_the_model_can_take_it():
    session = FakeSession(IMAGE_RESULT)
    tools = by_name(agent_tools.file_read_tools(session, tool_images=True))
    out = call(tools["read_file"], path="p.pdf", **{"as": "images"})
    assert out == [
        {"type": "text", "text": "META"},
        {"type": "image", "base64": "QUJD", "mime_type": "image/jpeg"},
    ]
    assert "images" not in session.calls[-1][1]
    assert session.calls[-1][1]["as"] == "images"


def test_text_fallback_when_it_cannot():
    session = FakeSession(IMAGE_RESULT)
    tools = by_name(agent_tools.file_read_tools(session, tool_images=False))
    out = call(tools["read_file"], path="p.pdf")
    assert out == "META"
    assert session.calls[-1][1]["images"] is False


def test_tool_message_keeps_a_content_block_list():
    session = FakeSession(IMAGE_RESULT)
    tools = by_name(agent_tools.file_read_tools(session, tool_images=True))
    message = asyncio.run(
        tools["read_file"].ainvoke({"name": "read_file", "args": {"path": "p.pdf"}, "id": "c1", "type": "tool_call"})
    )
    assert isinstance(message, ToolMessage)
    assert isinstance(message.content, list)
    assert message.content[1]["type"] == "image"
