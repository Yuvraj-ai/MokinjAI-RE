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


# -- Task 19: image selection and sizing in the runtime ------------------------ #

import subprocess  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from app.services import agent_runtime  # noqa: E402
from app.services.agent_runtime import (  # noqa: E402
    _plan_slot,
    _sandbox_config,
    stream_turn,
    uses_office_image,
)
from app.services.file_switches import FileSwitches  # noqa: E402
from app.services.sandbox import budget  # noqa: E402
from app.services.sandbox.backends import SandboxConfig  # noqa: E402
from app.services.sandbox.docker_backend import office_image_ready  # noqa: E402
from unit_tests.file_tools_helpers import (  # noqa: E402
    Capture,
    encryption_key,  # noqa: F401  (fixture)
    install_runtime,
    setup_agent,
)

OFFICE_IMAGE = "mokinjay-sandbox-office:1"


def _validated(*sizes: int):
    return SimpleNamespace(attached_documents=[SimpleNamespace(file_size=size) for size in sizes])


@pytest.mark.parametrize(
    ("switches", "files", "expected"),
    [
        (None, True, False),
        (FileSwitches(False, True, False), True, True),
        (FileSwitches(False, True, False), False, True),
        (FileSwitches(True, False, False), True, True),
        (FileSwitches(True, False, False), False, False),
        (FileSwitches(False, False, False), True, False),
        (FileSwitches(False, False, True), True, False),
    ],
)
def test_uses_office_image_truth_table(switches, files, expected):
    assert uses_office_image(switches, files_in_play=files) is expected


def test_sandbox_config_office_persist_without_files():
    config, reserved = _sandbox_config(_validated(), persist_output=True, office=True)
    assert config.image == OFFICE_IMAGE
    assert config.office_tmpfs_mb == 128
    assert config.memory_mb == 920 and reserved == 920


def test_sandbox_config_office_upload_only_run():
    config, reserved = _sandbox_config(_validated(2**20), office=True)
    assert config.image == OFFICE_IMAGE
    assert config.memory == "640m" and reserved == 640
    assert config.office_tmpfs_mb == 128


def test_office_flag_wins_over_the_office_tmpfs_argument():
    config, _ = _sandbox_config(
        _validated(), persist_output=True, office=True, office_tmpfs_mb=7
    )
    assert config.office_tmpfs_mb == 128


def test_plan_slot_office_reserves_the_container_memory():
    config, slot = _plan_slot("ws", _validated(), persist_output=True, office=True)
    assert slot is not None and slot.mb == config.memory_mb == 920


def test_runs_without_office_are_unchanged():
    config, reserved = _sandbox_config(_validated(), persist_output=True)
    assert reserved == 792 and config.image == SandboxConfig().image
    assert config.office_tmpfs_mb == 0
    config, reserved = _sandbox_config(_validated())
    assert reserved == 0 and config.office_tmpfs_mb == 0
    assert _plan_slot("ws", _validated())[1] is None


async def test_two_office_jobs_share_the_memory_budget_in_fifo_order():
    budget.reset()
    try:
        _, first = _plan_slot("ws", _validated(), persist_output=True, office=True)
        _, second = _plan_slot("ws", _validated(), persist_output=True, office=True)
        assert budget.reserve("ws", 4096 - 920 - 100)  # room for one office run only
        positions: list[int] = []

        async def drain(request, out):
            async for position in request.wait():
                out.append(position)

        await drain(first, [])
        assert budget.used_mb("ws") == 4096 - 100
        waiting = asyncio.create_task(drain(second, positions))
        for _ in range(5):
            await asyncio.sleep(0)
        assert positions == [1] and not waiting.done()
        first.release()
        await asyncio.wait_for(waiting, 1)
        assert budget.used_mb("ws") == 4096 - 920 - 100 + 920
        second.release()
    finally:
        budget.reset()


class _Completed:
    def __init__(self, returncode):
        self.returncode = returncode
        self.stdout = self.stderr = ""


@pytest.mark.parametrize("backend", ["docker", "auto"])
def test_office_image_ready_inspects_the_image_for_docker_and_auto(monkeypatch, backend):
    seen = []

    def run(command, **kwargs):
        seen.append(command)
        return _Completed(0)

    monkeypatch.setattr(subprocess, "run", run)
    config = SandboxConfig(backend=backend)
    assert office_image_ready(config) is True
    assert seen[0][1:] == ["image", "inspect", OFFICE_IMAGE]
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: _Completed(1))
    assert office_image_ready(config) is False

    def missing(command, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "run", missing)
    assert office_image_ready(config) is False


def test_office_image_ready_trusts_the_daemon_on_instabox(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("must not call docker")

    monkeypatch.setattr(subprocess, "run", boom)
    assert office_image_ready(SandboxConfig(backend="instabox")) is True


@pytest.fixture
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _office_turn(
    db_session, session_factory, workspace, monkeypatch, *, switches, image_ready=True, label="", **kwargs
):
    agent, chat_session, execution = await setup_agent(db_session, workspace, label=label)
    monkeypatch.setattr(
        "app.services.agent_runtime.resolve_file_switches", lambda row: switches, raising=False
    )
    monkeypatch.setattr(
        "app.services.agent_runtime.office_image_ready", lambda config: image_ready, raising=False
    )
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    configs: list[SandboxConfig] = []
    original = agent_runtime._plan_slot

    def spy(*args, **options):
        config, slot = original(*args, **options)
        configs.append(config)
        return config, slot

    monkeypatch.setattr("app.services.agent_runtime._plan_slot", spy)
    events = [
        event
        async for event in stream_turn(
            workspace.id, chat_session.id, "hi", execution.id, **kwargs
        )
    ]
    return capture, configs, events


async def test_stream_turn_selects_the_office_image(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key, fixed_model_profile
):
    _, configs, _ = await _office_turn(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        switches=FileSwitches(False, True, False),
        file_features=True,
    )
    assert configs[0].image == OFFICE_IMAGE and configs[0].office_tmpfs_mb == 128


async def test_upload_only_without_files_and_v1_style_calls_use_the_base_image(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key, fixed_model_profile
):
    base = SandboxConfig.from_settings().image
    _, configs, _ = await _office_turn(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        switches=FileSwitches(True, False, False),
        file_features=True,
    )
    assert configs[0].image == base and configs[0].office_tmpfs_mb == 0
    _, configs, _ = await _office_turn(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        switches=FileSwitches(True, True, True),
        label=2,
    )
    assert configs[0].image == base and configs[0].office_tmpfs_mb == 0


async def test_missing_office_image_falls_back_to_the_base_image_with_an_unavailable_card(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key, fixed_model_profile
):
    warnings: list[str] = []
    monkeypatch.setattr(
        agent_runtime.logger, "warning", lambda message, *a, **k: warnings.append(str(message))
    )
    capture, configs, events = await _office_turn(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        switches=FileSwitches(False, True, False),
        image_ready=False,
        file_features=True,
    )
    assert configs[0].image == SandboxConfig.from_settings().image
    assert configs[0].office_tmpfs_mb == 0
    names = {tool.name for tool in capture.tools if hasattr(tool, "name")}
    assert not names & {"office_render", "office_recalculate", "office_convert"}
    text = "Office tools (the office sandbox image is not built on this host)"
    cards = [
        e for e in events if e["event"] == "activity" and e["data"].get("type") == "unavailable"
    ]
    assert len(cards) == 1 and text in cards[0]["data"]["names"]
    assert sum(1 for w in warnings if "office" in w.lower()) == 1


# -- attachment, prompt block and guide (plan Task 20) --------------------- #

from app.services.agent_runtime import (  # noqa: E402
    FILE_PROMPT_OFFICE_RENDER,
    FILE_PROMPT_OFFICE_WRITE,
    build_tools,
    file_prompt_block,
)
from app.services.file_switches import FileSwitches  # noqa: E402
from app.services.sandbox.backends import SandboxConfig  # noqa: E402
from unit_tests.file_tools_helpers import DockerLikeSession  # noqa: E402
from unit_tests.test_file_tools_agent import make_validated, user_row, warnings_log  # noqa: E402,F401

OFFICE_NAMES = {"office_recalculate", "office_render", "office_convert"}
ON = FileSwitches(True, True, False)


async def attached_tools(
    db_session, workspace, switches, *, office, session=None, validated=None, unavailable=None
):
    return await build_tools(
        db_session, workspace.id, validated or make_validated(), session or DockerLikeSession(),
        depth=0, filenames=[], unavailable=unavailable, file_switches=switches,
        **({"office": True} if office else {}),
    )


async def test_office_tools_attach_with_the_office_image(db_session, test_workspace):
    tools = await attached_tools(db_session, test_workspace, ON, office=True)
    assert OFFICE_NAMES <= {t.name for t in tools}
    read_only = await attached_tools(
        db_session, test_workspace, FileSwitches(True, False, False), office=True
    )
    assert {t.name for t in read_only} & OFFICE_NAMES == {"office_render"}
    guide = {t.name: t for t in tools}["file_format_guide"]
    assert "office_recalculate" in guide.invoke({"format": "xlsx"})


async def test_office_tools_do_not_attach_without_office_or_docker(db_session, test_workspace):
    tools = await attached_tools(db_session, test_workspace, ON, office=False)
    assert not {t.name for t in tools} & OFFICE_NAMES
    guide = {t.name: t for t in tools}["file_format_guide"]
    assert "office_recalculate" not in guide.invoke({"format": "xlsx"})
    subprocess_session = DockerLikeSession(config=SandboxConfig(backend="subprocess"))
    tools = await attached_tools(
        db_session, test_workspace, ON, office=True, session=subprocess_session
    )
    assert tools == []


def test_prompt_block_mentions_the_office_tools():
    assert FILE_PROMPT_OFFICE_RENDER == (
        " Use office_render to look at a document before you deliver it."
    )
    assert FILE_PROMPT_OFFICE_WRITE == (
        " Use office_recalculate after you save a workbook with formulas, and office_convert to "
        "turn an old .doc, .xls, .ppt, .odt, .ods or .odp file into docx, xlsx or pptx."
    )
    plain = file_prompt_block(ON, write=True)
    both = file_prompt_block(ON, write=True, office=True)
    assert both == plain + FILE_PROMPT_OFFICE_RENDER + FILE_PROMPT_OFFICE_WRITE
    for name in ("office_recalculate", "office_render", "office_convert"):
        assert name in both
    read_switches = FileSwitches(True, False, False)
    read_only = file_prompt_block(read_switches, write=False, office=True)
    assert read_only == file_prompt_block(read_switches, write=False) + FILE_PROMPT_OFFICE_RENDER
    assert "office_recalculate" not in read_only and "office_render" in read_only
    assert file_prompt_block(ON, write=True, office=False) == plain


async def test_user_tool_named_like_an_office_tool_is_skipped(
    db_session, test_workspace, warnings_log
):
    validated = make_validated(
        workspace_tools=[user_row("office_render")], effective_tools=("office_render",)
    )
    unavailable: list[str] = []
    tools = await attached_tools(
        db_session, test_workspace, ON, office=True, validated=validated, unavailable=unavailable
    )
    assert [t.name for t in tools].count("office_render") == 1
    assert unavailable == ["Tool office_render (name reserved by a built-in file tool)"]
    assert any("reserved" in r.getMessage() for r in warnings_log.records)
