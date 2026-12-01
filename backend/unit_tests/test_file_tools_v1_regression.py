"""Characterisation tests: `/v1`-style turns and agents without file features keep
today's tools, sandbox mode, prompt and message shapes (file-tools plan Task 0).

These pass on the unchanged code and are rerun unchanged after the file features land.
"""

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.models.chat_file import ChatFile
from app.models.execution import Execution  # noqa: F401  (registers the model)
from app.services.agent_composition import AgentInput, validate_agent
from app.services.agent_runtime import build_tools, stream_turn
from unit_tests.file_tools_helpers import (
    Capture,
    DockerLikeSession,
    encryption_key,  # noqa: F401  (fixture)
    install_runtime,
    legacy_python_description,
    setup_agent,
)


class _Spy:
    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        raise AssertionError("the file switches must not be consulted for a /v1-style turn")


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


@pytest.mark.asyncio
async def test_v1_style_turn_gets_no_file_features(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    agent, chat_session, execution = await setup_agent(
        db_session, test_workspace, attach=["handbook.txt"]
    )
    # Area h's column does not exist yet; a plain attribute makes the assertions hold
    # against real data later and catches a build_tools that reads agent.files directly.
    agent.files = {"document_upload": True, "document_output": True, "media_upload": ["image"]}
    spy = _Spy()
    monkeypatch.setattr("app.services.agent_runtime.resolve_file_switches", spy, raising=False)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)

    events = [
        event
        async for event in stream_turn(test_workspace.id, chat_session.id, "hi", execution.id)
    ]

    assert events  # the turn ran
    assert [tool.name for tool in capture.tools] == ["execute_python"]
    assert capture.tools[0].description == legacy_python_description("none")
    assert getattr(capture.sessions[0], "persist_output", False) is False
    prompt = capture.prompts[-1]
    for banned in ("read_file", "write_file", "[fileops", "not delivered", "cannot process images"):
        assert banned not in prompt
    count = (await db_session.execute(select(func.count()).select_from(ChatFile))).scalar_one()
    assert count == 0
    assert all(isinstance(message.content, str) for message in capture.payloads[-1]["messages"])
    assert spy.calls == []


@pytest.mark.asyncio
async def test_v1_style_turn_gets_no_guide_tool_or_sentence(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    agent, chat_session, execution = await setup_agent(
        db_session, test_workspace, attach=["handbook.txt"]
    )
    agent.files = {"document_upload": True, "document_output": True, "media_upload": ["image"]}
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)

    events = [
        event
        async for event in stream_turn(test_workspace.id, chat_session.id, "hi", execution.id)
    ]

    assert events
    assert "file_format_guide" not in [tool.name for tool in capture.tools]
    assert "file_format_guide" not in capture.tools[0].description
    assert "file_format_guide" not in capture.prompts[-1]


@pytest.mark.asyncio
async def test_legacy_build_tools_with_attached_files_unchanged(
    db_session, test_workspace, monkeypatch
):
    from app.models.knowledge import DOCUMENT_STATUS_STORED, Document
    from unit_tests.factories import build_model

    profile = build_model(test_workspace.id, name="Primary")
    db_session.add(profile)
    await db_session.commit()
    document = Document(
        workspace_id=test_workspace.id,
        filename="handbook.txt",
        file_url="workspaces/x/files/y",
        file_size=10,
        mime_type="text/plain",
        status=DOCUMENT_STATUS_STORED,
    )
    db_session.add(document)
    await db_session.commit()
    await db_session.refresh(document)
    validated = await validate_agent(
        db_session,
        test_workspace.id,
        AgentInput(
            name="A", description=None, llm_profile_id=profile.id, system_prompt="You help.",
            source_prompt_id=None, params={}, structured_output_id=None, web_search=None,
            skill_ids=[], tool_ids=[], folders=[], documents=[document.id],
        ),
        agent_id=None,
    )

    tools = await build_tools(
        db_session, test_workspace.id, validated, DockerLikeSession(),
        depth=0, filenames=["handbook.txt"],
    )

    assert {tool.name for tool in tools} == {"execute_python"}
    assert tools[0].description == legacy_python_description("handbook.txt")


def test_public_router_never_opts_in():
    router = Path(__file__).resolve().parents[1] / "app" / "routers" / "public.py"
    text = router.read_text()
    assert "file_features" not in text
    assert "persist_output" not in text


@pytest.mark.asyncio
async def test_v1_style_turn_with_persisted_switches_gets_no_file_features(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    agent, chat_session, execution = await setup_agent(
        db_session,
        test_workspace,
        attach=["handbook.txt"],
        files={"media_upload": ["image"], "document_upload": True, "document_output": True},
    )
    spy = _Spy()
    monkeypatch.setattr("app.services.agent_runtime.resolve_file_switches", spy, raising=False)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)

    events = [
        event
        async for event in stream_turn(test_workspace.id, chat_session.id, "hi", execution.id)
    ]

    assert events
    assert [tool.name for tool in capture.tools] == ["execute_python"]
    assert capture.tools[0].description == legacy_python_description("none")
    assert getattr(capture.sessions[0], "persist_output", False) is False
    prompt = capture.prompts[-1]
    for banned in ("read_file", "write_file", "[fileops", "not delivered", "cannot process images"):
        assert banned not in prompt
    count = (await db_session.execute(select(func.count()).select_from(ChatFile))).scalar_one()
    assert count == 0
    assert all(isinstance(message.content, str) for message in capture.payloads[-1]["messages"])
    assert spy.calls == []


def test_public_router_untouched_by_agent_files():
    text = (Path(__file__).resolve().parents[1] / "app" / "routers" / "public.py").read_text()
    for name in (
        "resolve_file_switches",
        "media_notice",
        "AgentFiles",
        "check_upload_allowed",
        "normalise_files",
    ):
        assert name not in text


@pytest.mark.asyncio
async def test_v1_style_turn_with_all_switches_on_gets_no_office_features(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    from app.config import get_settings
    from app.services import agent_runtime

    agent, chat_session, execution = await setup_agent(
        db_session, test_workspace, attach=["handbook.txt"]
    )
    agent.files = {"document_upload": True, "document_output": True, "media_upload": ["image"]}
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    configs = []
    make_session = agent_runtime._make_session

    def spy_session(config, *args, **kwargs):
        configs.append(config)
        return make_session(config, *args, **kwargs)

    monkeypatch.setattr(agent_runtime, "_make_session", spy_session)

    events = [
        event
        async for event in stream_turn(test_workspace.id, chat_session.id, "hi", execution.id)
    ]

    assert events
    assert configs and configs[-1].image == get_settings().SANDBOX_IMAGE
    assert configs[-1].office_tmpfs_mb == 0
    office = {"office_recalculate", "office_render", "office_convert"}
    assert not {t.name for t in capture.tools} & office
    assert "office_" not in capture.prompts[-1]
