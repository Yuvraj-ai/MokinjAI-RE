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


# -- Python tool modes (Task 13b) ------------------------------------------ #

from app.schemas.tool import ToolSchema  # noqa: E402
from app.services.sandbox.session import ExecResult, ToolResult  # noqa: E402


class PythonSession:
    def __init__(self, *, persist_output: bool, result=None, tool_result=None):
        self.persist_output = persist_output
        self.result = result
        self.tool_result = tool_result

    def execute_python(self, code, files=None, timeout=None):
        return self.result

    def execute_tool(self, name, arguments, timeout=None):
        return self.tool_result


def python_description(mode):
    return agent_tools.sandbox_python_tool(PythonSession(persist_output=False), [], mode=mode).description


def test_python_tool_modes():
    assert python_description("legacy") == LEGACY_PYTHON_DESCRIPTION.format(mounted="none")
    assert "/app/output" not in python_description("files")
    persist = python_description("persist")
    assert "/app/output" in persist and "last for the run" in persist and "not delivered" in persist
    assert "file_format_guide" not in python_description("legacy")
    for mode in ("files", "persist"):
        assert "call file_format_guide for that format" in python_description(mode)


def test_python_tool_default_mode_is_legacy():
    tool = agent_tools.sandbox_python_tool(PythonSession(persist_output=False), ["a.txt"])
    assert tool.description == legacy_python_description("a.txt")


def test_python_tool_persist_json():
    result = ExecResult(
        stdout="o",
        stderr="",
        error=None,
        delta={"added": ["a.xlsx"], "changed": ["b.md"], "removed": ["c.txt"]},
        delivered=[{"name": "a.xlsx", "size": 3}],
        not_delivered=[{"name": "b.md", "reason": "not_utf8"}],
    )
    tool = agent_tools.sandbox_python_tool(PythonSession(persist_output=True, result=result), [], mode="persist")
    payload = json.loads(call(tool, code="x"))
    assert set(payload) == {"stdout", "stderr", "ok", "error", "files", "delivered", "not_delivered", "status"}
    assert payload["files"] == ["a.xlsx", "b.md"]
    assert payload["delivered"] == ["a.xlsx"]
    assert payload["not_delivered"] == [{"name": "b.md", "reason": "not_utf8"}]
    assert "Not delivered" in payload["status"]


def test_python_tool_legacy_json_unchanged():
    from app.services.sandbox.session import GeneratedFile

    result = ExecResult(
        stdout="o", stderr="", error=None, generated_files=[GeneratedFile(name="x.txt", size=1, data=b"x")]
    )
    tool = agent_tools.sandbox_python_tool(PythonSession(persist_output=False, result=result), [])
    payload = json.loads(call(tool, code="x"))
    assert list(payload) == ["stdout", "stderr", "ok", "error", "files"]
    assert payload["files"] == ["x.txt"]


SCHEMA = ToolSchema(name="mk", description="d", parameters=[])


def test_user_tool_persist_json_reports_not_delivered():
    result = ToolResult(
        result=1,
        stdout="",
        stderr="",
        error=None,
        delivered=[{"name": "ok.txt", "size": 1}],
        not_delivered=[{"name": "x.xlsx", "reason": "invalid_format"}],
    )
    tool = agent_tools.user_tool(SCHEMA, PythonSession(persist_output=True, tool_result=result))
    payload = json.loads(call(tool))
    assert payload["result"] == 1
    assert payload["delivered"] == ["ok.txt"]
    assert payload["not_delivered"] == [{"name": "x.xlsx", "reason": "invalid_format"}]
    assert "Not delivered" in payload["status"] and "x.xlsx" in payload["status"]


def test_user_tool_legacy_json_unchanged():
    result = ToolResult(result=1, stdout="", stderr="", error=None)
    tool = agent_tools.user_tool(SCHEMA, PythonSession(persist_output=False, tool_result=result))
    assert list(json.loads(call(tool))) == ["result", "stdout", "stderr"]


# -- Switches, attach rules, collisions and the prompt block (Task 14) ------- #

import inspect  # noqa: E402
import logging  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from langchain_core.tools import StructuredTool  # noqa: E402

from app.logging import logger as app_logger  # noqa: E402
from app.services import agent_runtime  # noqa: E402
from app.services.agent_runtime import _system_prompt, build_tools, file_prompt_block  # noqa: E402
from app.services.file_switches import FileSwitches  # noqa: E402
from app.services.sandbox.backends import SandboxConfig  # noqa: E402
from unit_tests.file_tools_helpers import DockerLikeSession  # noqa: E402

READ = {"inspect_file", "list_files", "find_files", "grep_files", "read_file"}
WRITE = {"write_file", "edit_file"}
GUIDE = {"file_format_guide"}


@pytest.fixture
def warnings_log(caplog):
    app_logger.addHandler(caplog.handler)
    caplog.set_level(logging.WARNING)
    yield caplog
    app_logger.removeHandler(caplog.handler)


def make_validated(*, attached=False, workspace_tools=(), effective_tools=()):
    return SimpleNamespace(
        workspace_tools=list(workspace_tools),
        effective_tools=tuple(effective_tools),
        data_sources=[],
        selected_skills=[],
        resolved_skills=None,
        connectors=[],
        subagents=[],
        web_search=None,
        attached_documents=[SimpleNamespace(file_size=10)] if attached else [],
        profile=SimpleNamespace(provider="custom", model_id="x", input_modalities=["text"]),
        agent_id="a1",
    )


async def tool_names(db_session, workspace, validated, switches, session=None, unavailable=None):
    tools = await build_tools(
        db_session, workspace.id, validated, session or DockerLikeSession(),
        depth=0, filenames=[], unavailable=unavailable, file_switches=switches,
    )
    return [t.name for t in tools]


@pytest.mark.parametrize("upload", [False, True])
@pytest.mark.parametrize("output", [False, True])
@pytest.mark.parametrize("attached", [False, True])
async def test_gating_matrix(db_session, test_workspace, upload, output, attached):
    switches = FileSwitches(document_upload=upload, document_output=output, media_upload=False)
    names = set(await tool_names(db_session, test_workspace, make_validated(attached=attached), switches))
    expected = set()
    if upload or attached or output:
        expected |= READ | {"execute_python"} | GUIDE
    if output:
        expected |= WRITE
    assert names == expected


async def test_no_switches_with_attached_docs_is_legacy(db_session, test_workspace):
    names = await tool_names(db_session, test_workspace, make_validated(attached=True), None)
    assert names == ["execute_python"]


@pytest.mark.parametrize("output", [False, True])
async def test_python_tool_mode_follows_document_output(db_session, test_workspace, output):
    tools = await build_tools(
        db_session, test_workspace.id, make_validated(), DockerLikeSession(),
        depth=0, filenames=[], file_switches=FileSwitches(True, output, False),
    )
    description = {t.name: t.description for t in tools}["execute_python"]
    assert ("last for the run" in description) is output
    assert ("/app/output" in description) is output


async def test_subprocess_session_gets_no_file_tools(db_session, test_workspace):
    session = DockerLikeSession(config=SandboxConfig(backend="subprocess"))
    names = await tool_names(db_session, test_workspace, make_validated(), FileSwitches(True, True, False), session)
    assert names == []


async def test_auto_backend_session_attaches_file_tools(db_session, test_workspace):
    session = DockerLikeSession(config=SandboxConfig(backend="auto"))
    names = set(await tool_names(db_session, test_workspace, make_validated(), FileSwitches(True, True, False), session))
    assert names == READ | WRITE | {"execute_python"} | GUIDE


def test_subagent_runner_passes_no_switches():
    source = inspect.getsource(agent_runtime._subagent_runner)
    assert "build_tools(" in source
    assert "file_switches=" not in source


USER_CODE = '''def {name}(path: str) -> str:
    """Read.

    Args:
        path: the path
    """
    return path
'''


def user_row(name):
    return SimpleNamespace(name=name, code=USER_CODE.format(name=name))


ON = FileSwitches(True, True, False)


@pytest.mark.parametrize("name", ["read_file", "READ_FILE"])
async def test_user_tool_named_like_a_file_tool_is_skipped(db_session, test_workspace, warnings_log, name):
    validated = make_validated(workspace_tools=[user_row(name)], effective_tools=(name,))
    unavailable: list[str] = []
    names = await tool_names(db_session, test_workspace, validated, ON, unavailable=unavailable)
    assert names.count("read_file") == 1 and "READ_FILE" not in names
    assert unavailable == [f"Tool {name} (name reserved by a built-in file tool)"]
    assert len([r for r in warnings_log.records if "reserved" in r.getMessage()]) == 1


async def test_connector_and_builtin_tools_named_like_file_tools_are_skipped(
    db_session, test_workspace, monkeypatch, warnings_log
):
    async def fake_load(instances):
        return [StructuredTool.from_function(lambda: "x", name="read_file", description="theirs")], []

    entry = SimpleNamespace(key="list_files", function=lambda: "x", description="theirs")
    monkeypatch.setattr(agent_runtime, "load_connector_tools", fake_load)
    monkeypatch.setattr(agent_runtime, "list_builtin_tools", lambda: [entry])
    validated = make_validated(effective_tools=("list_files",))
    validated.connectors = [object()]
    unavailable: list[str] = []
    tools = await build_tools(
        db_session, test_workspace.id, validated, DockerLikeSession(),
        depth=0, filenames=[], unavailable=unavailable, file_switches=ON,
    )
    assert all(t.description != "theirs" for t in tools)
    assert {t.name for t in tools} == READ | WRITE | {"execute_python"} | GUIDE
    assert sorted(unavailable) == [
        "Tool list_files (name reserved by a built-in file tool)",
        "Tool read_file (name reserved by a built-in file tool)",
    ]
    assert len([r for r in warnings_log.records if "reserved" in r.getMessage()]) == 2


@pytest.mark.parametrize("name", ["file_format_guide", "FILE_FORMAT_GUIDE"])
async def test_user_tool_named_file_format_guide_is_skipped(db_session, test_workspace, warnings_log, name):
    validated = make_validated(workspace_tools=[user_row(name)], effective_tools=(name,))
    unavailable: list[str] = []
    names = await tool_names(db_session, test_workspace, validated, ON, unavailable=unavailable)
    assert names.count("file_format_guide") == 1 and "FILE_FORMAT_GUIDE" not in names
    assert unavailable == [f"Tool {name} (name reserved by a built-in file tool)"]
    assert len([r for r in warnings_log.records if "reserved" in r.getMessage()]) == 1


@pytest.mark.parametrize("switches", [ON, FileSwitches(True, False, False)])
async def test_guide_attaches_right_after_execute_python(db_session, test_workspace, switches):
    names = await tool_names(db_session, test_workspace, make_validated(), switches)
    assert names[-2:] == ["execute_python", "file_format_guide"]


async def test_guide_not_attached_without_file_features(db_session, test_workspace):
    assert await tool_names(db_session, test_workspace, make_validated(attached=True), None) == ["execute_python"]
    assert await tool_names(db_session, test_workspace, make_validated(), FileSwitches(False, False, False)) == []
    subprocess_session = DockerLikeSession(config=SandboxConfig(backend="subprocess"))
    assert await tool_names(db_session, test_workspace, make_validated(), ON, subprocess_session) == []


async def test_collision_ignored_when_features_off(db_session, test_workspace):
    validated = make_validated(workspace_tools=[user_row("read_file")], effective_tools=("read_file",))
    assert await tool_names(db_session, test_workspace, validated, None) == ["read_file"]


# -- prompt block ---------------------------------------------------------- #


def test_prompt_block_contents():
    full = file_prompt_block(ON, write=True)
    for phrase in (
        "use the file tools first",
        "execute_python only when no file tool fits",
        "never claim",
        "/app/work",
        "/app/output",
        "not delivered",
    ):
        assert phrase in full
    read_only = file_prompt_block(FileSwitches(True, False, False), write=False)
    for phrase in ("use the file tools first", "execute_python only when no file tool fits", "never claim", "/app/work"):
        assert phrase in read_only
    assert "/app/output" not in read_only and "not delivered" not in read_only
    assert "call file_format_guide for that format" in full
    assert "call file_format_guide for that format" in read_only


def prompt_validated():
    return SimpleNamespace(resolved_skills=SimpleNamespace(menu=[]), data_sources=[])


def test_system_prompt_places_the_block_before_unavailable():
    text = _system_prompt(
        "Base.", prompt_validated(), unavailable=["Connector X (unreachable)"], file_block="FILE-BLOCK"
    )
    assert text.index("FILE-BLOCK") < text.index("unavailable for this run")


def test_system_prompt_unchanged_without_a_block():
    assert _system_prompt("Base.", prompt_validated()) == "Base."
    assert _system_prompt("Base.", prompt_validated(), file_block=None) == "Base."


# -- Scripted runs through the real tool middleware (Task 14b) --------------- #

from langchain.agents import create_agent  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from app.services import agent_resilience  # noqa: E402
from unit_tests.fakes import ScriptedChatModel, tool_call_message  # noqa: E402
from unit_tests.file_tools_helpers import LedgerFakeSession, RecordingScriptedChatModel  # noqa: E402


async def run_script(session, script, *, tool_images=False, model=None):
    tools = [
        *agent_tools.file_read_tools(session, tool_images=tool_images),
        *agent_tools.file_write_tools(session),
    ]
    agent = create_agent(
        model or ScriptedChatModel(script=list(script)), tools, middleware=agent_resilience.tool_middleware()
    )
    out = await agent.ainvoke({"messages": [("user", "go")]})
    return [m for m in out["messages"] if isinstance(m, ToolMessage)], out


async def test_scripted_read_then_edit_succeeds(tmp_path):
    session = LedgerFakeSession(str(tmp_path))
    target = tmp_path / "output" / "a.txt"
    target.write_text("x\n")
    messages, out = await run_script(
        session,
        [
            tool_call_message("read_file", "1", {"path": "a.txt", "limit": 1000}),
            tool_call_message("edit_file", "2", {"path": "a.txt", "old_string": "x", "new_string": "y"}),
            AIMessage(content="done"),
        ],
    )
    assert [m.status for m in messages] == ["success", "success"]
    assert "-x" in messages[1].content and "+y" in messages[1].content
    assert target.read_text() == "y\n"
    assert out["messages"][-1].content == "done"


async def test_scripted_edit_without_read_is_not_counted_as_a_failure(tmp_path):
    session = LedgerFakeSession(str(tmp_path))
    (tmp_path / "output" / "a.txt").write_text("x\n")
    edit = {"path": "a.txt", "old_string": "x", "new_string": "y"}
    messages, _ = await run_script(
        session,
        [
            *[tool_call_message("edit_file", str(n), edit) for n in range(4)],
            tool_call_message("read_file", "r", {"path": "a.txt"}),
            tool_call_message("edit_file", "5", edit),
            AIMessage(content="done"),
        ],
    )
    first_four = messages[:4]
    assert all("edit_file needs a read first" in m.content for m in first_four)
    assert all(m.content != agent_resilience.TOOL_BLOCKED_MESSAGE for m in messages)
    assert all(m.status != "error" for m in messages)
    assert "+y" in messages[-1].content
    assert (tmp_path / "output" / "a.txt").read_text() == "y\n"


@pytest.mark.parametrize("tool_images", [True, False])
async def test_scripted_image_result_reaches_the_next_model_call(tmp_path, tool_images):
    image = {"mime_type": "image/jpeg", "base64": "QUJD"}
    session = LedgerFakeSession(str(tmp_path), image=image)
    (tmp_path / "output" / "a.txt").write_text("x\n")
    model = RecordingScriptedChatModel(
        script=[tool_call_message("read_file", "1", {"path": "a.txt"}), AIMessage(content="done")],
        seen=[],
    )
    messages, _ = await run_script(session, [], tool_images=tool_images, model=model)
    tool_message = [m for m in model.seen[1] if isinstance(m, ToolMessage)][0]
    if tool_images:
        assert isinstance(tool_message.content, list)
        assert any(item.get("type") == "image" for item in tool_message.content)
    else:
        assert isinstance(tool_message.content, str)
        assert session.calls[0][1]["images"] is False


# -- file_format_guide (area c) --


def test_file_format_guide_tool_shape():
    tool = agent_tools.file_format_guide_tool()
    assert tool.name == "file_format_guide"
    schema = tool.args_schema.model_json_schema()
    assert schema["required"] == ["format"]
    assert schema["properties"]["format"]["type"] == "string"
    assert "xlsx, docx, pptx, pdf" in tool.description


def test_file_format_guide_returns_the_pack():
    text = call(agent_tools.file_format_guide_tool(), format="docx")
    assert isinstance(text, str)
    assert text.startswith("# docx documents")
    assert "# Common rules for files" in text


def test_unknown_format_is_text_not_error():
    text = call(agent_tools.file_format_guide_tool(), format="nope")
    assert text == "Unknown format 'nope'. Valid formats: xlsx, docx, pptx, pdf."


@pytest.mark.parametrize("value", [None, 5, ["xlsx"]])
def test_non_string_format_is_text_not_error(value):
    tool = agent_tools.file_format_guide_tool()
    text = call(tool, format=value)
    assert text.startswith("Unknown format ")
    assert "xlsx, docx, pptx, pdf" in text
    assert tool.args_schema.model_json_schema()["required"] == ["format"]


def test_format_value_is_bounded_in_the_echo():
    tool = agent_tools.file_format_guide_tool()
    assert len(call(tool, format="z" * 5000)) < 120
    assert call(tool, format="").startswith("Unknown format ''")


def test_file_format_guide_office_flag():
    assert "office_render" in call(agent_tools.file_format_guide_tool(office=True), format="docx")
    assert "office_render" not in call(agent_tools.file_format_guide_tool(), format="docx")


def test_file_format_guide_accepts_any_letter_case_and_dot():
    tool = agent_tools.file_format_guide_tool()
    assert call(tool, format=".XLSX") == call(tool, format="xlsx")
