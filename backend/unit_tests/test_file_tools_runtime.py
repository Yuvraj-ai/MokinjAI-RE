"""`stream_turn` file-features plumbing (file-tools plan Tasks 16a and 16b)."""

import pytest

from app.services.agent_runtime import _plan_slot, stream_turn
from app.services.file_switches import FileSwitches
from unit_tests.file_tools_helpers import (
    Capture,
    encryption_key,  # noqa: F401  (fixture)
    install_runtime,
    setup_agent,
)


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _run(db_session, session_factory, workspace, monkeypatch, *, switches, file_features=True):
    agent, chat_session, execution = await setup_agent(db_session, workspace)
    calls: list = []

    def resolver(agent_row):
        calls.append(agent_row)
        return switches

    monkeypatch.setattr("app.services.agent_runtime.resolve_file_switches", resolver, raising=False)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    kwargs = {"file_features": True} if file_features else {}
    events = [
        event
        async for event in stream_turn(workspace.id, chat_session.id, "hi", execution.id, **kwargs)
    ]
    assert events
    return capture, calls


@pytest.mark.asyncio
async def test_file_features_off_never_calls_the_resolver(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, calls = await _run(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        switches=FileSwitches(True, True, True),
        file_features=False,
    )
    assert calls == []
    assert capture.sessions[0].persist_output is False
    assert capture.graph_calls[-1][3].get("file_block") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("switches", "expected"),
    [
        (FileSwitches(True, False, False), False),
        (FileSwitches(False, True, False), True),
    ],
)
async def test_persist_mode_only_when_document_output_is_on(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key, switches, expected
):
    capture, calls = await _run(
        db_session, session_factory, test_workspace, monkeypatch, switches=switches
    )
    assert len(calls) == 1
    assert capture.sessions[0].persist_output is expected


@pytest.mark.asyncio
async def test_file_features_on_passes_switches_and_the_prompt_block(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, _ = await _run(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        switches=FileSwitches(True, True, False),
    )
    assert "read_file" in [tool.name for tool in capture.tools]
    assert capture.graph_calls[-1][3]["file_block"] is not None


def test_persist_run_reserves_memory_without_files(test_workspace):
    class _NoFiles:
        attached_documents: list = []

    config, slot = _plan_slot(test_workspace.id, _NoFiles(), persist_output=True)
    assert slot is not None
    assert slot.mb == 792
    assert config.memory_mb == 792
