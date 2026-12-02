"""`stream_turn` file-features plumbing (file-tools plan Tasks 16a to 16d)."""

import json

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


# -- Task 16b: run-end delivery and the end paths ---------------------------- #

import logging  # noqa: E402

from langchain_core.messages import AIMessage, AIMessageChunk  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.models.chat import ChatMessage  # noqa: E402
from app.models.chat_file import ChatFile  # noqa: E402
from app.services import agent_runtime  # noqa: E402
from app.services.sandbox.budget import SandboxBusy  # noqa: E402
from app.services.sandbox.session import GeneratedFile, RunOutputs  # noqa: E402
from unit_tests.fakes_storage import MemoryStorage  # noqa: E402
from unit_tests.file_tools_helpers import DockerLikeSession  # noqa: E402

_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _Outputs(DockerLikeSession):
    outputs: RunOutputs = RunOutputs([], [])
    collected = 0

    def collect_run_outputs(self) -> RunOutputs:
        type(self).collected += 1
        return type(self).outputs


class _Graph:
    """Streams one text chunk (unless `quiet`), optionally raises, then ends normally."""

    def __init__(self, *, text="partial", raises=None, quiet=False):
        self.text, self.raises, self.quiet = text, raises, quiet

    async def astream_events(self, payload, version, config=None):
        if not self.quiet:
            yield {
                "event": "on_chat_model_stream",
                "metadata": {},
                "data": {"chunk": AIMessageChunk(content=self.text)},
            }
        if self.raises is not None:
            raise self.raises
        yield {
            "event": "on_chain_end",
            "name": "LangGraph",
            "parent_ids": [],
            "metadata": {},
            "data": {"output": {"messages": [AIMessage(content=self.text)]}},
        }


async def _setup_run(
    db_session, session_factory, workspace, monkeypatch, user, *, outputs, graph=None, persist=True
):
    agent, chat_session, execution = await setup_agent(db_session, workspace)
    chat_session.created_by = user.id
    await db_session.commit()
    for row in (workspace, agent, chat_session, execution):
        await db_session.refresh(row)
    storage = MemoryStorage()
    monkeypatch.setattr("app.services.agent_runtime.get_storage", lambda: storage)
    monkeypatch.setattr(
        "app.services.agent_runtime.resolve_file_switches",
        lambda a: FileSwitches(False, persist, False),
        raising=False,
    )
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    _Outputs.outputs = outputs
    _Outputs.collected = 0

    def make_session(config, validated, data_dir, persist_output=False):
        session = _Outputs(data_dir=data_dir, persist_output=persist_output)
        capture.sessions.append(session)
        return session

    monkeypatch.setattr("app.services.agent_runtime._make_session", make_session)
    if graph is not None:
        monkeypatch.setattr("app.services.agent_runtime.build_graph", lambda *a, **k: graph)
    return agent, chat_session, execution, storage


def _stream(workspace, chat_session, execution):
    return stream_turn(workspace.id, chat_session.id, "hi", execution.id, file_features=True)


async def _assistant(db_session, session_id):
    return (
        (
            await db_session.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def _files(db_session):
    result = await db_session.execute(select(ChatFile).execution_options(populate_existing=True))
    return result.scalars().all()


def _file_events(events):
    return [
        e["data"]
        for e in events
        if e["event"] == "activity"
        and e["data"].get("type") in ("files_delivered", "files_not_delivered")
    ]


@pytest.mark.asyncio
async def test_normal_completion_persists_files_and_emits_events(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    outputs = RunOutputs([GeneratedFile("a.md", 3, b"hey")], [])
    _, chat_session, execution, storage = await _setup_run(
        db_session, session_factory, test_workspace, monkeypatch, test_user, outputs=outputs
    )
    events = [e async for e in _stream(test_workspace, chat_session, execution)]
    assert events[-1]["event"] == "done"
    (delivered,) = _file_events(events)
    assert delivered["type"] == "files_delivered"
    assert [e["event"] for e in events].index("done") == len(events) - 1
    assert events[-2] == {"event": "activity", "data": delivered}
    assert [f["filename"] for f in delivered["files"]] == ["a.md"]
    assert set(delivered["files"][0]) >= {
        "id",
        "filename",
        "mime_type",
        "size",
        "category",
        "expires_at",
    }

    (row,) = await _files(db_session)
    (message,) = await _assistant(db_session, chat_session.id)
    assert row.origin == "generated"
    assert row.message_id == message.id
    assert row.execution_id == execution.id
    assert row.created_by == test_user.id
    assert row.id == delivered["files"][0]["id"]
    assert storage.objects[f"generated/{test_workspace.id}/{row.id}"] == b"hey"
    assert any(a.get("type") == "files_delivered" for a in message.activity)


@pytest.mark.asyncio
async def test_stop_path_keeps_files_when_the_message_is_saved(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    outputs = RunOutputs([GeneratedFile("a.md", 3, b"hey")], [])
    _, chat_session, execution, _ = await _setup_run(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        test_user,
        outputs=outputs,
        graph=_Graph(),
    )
    stream = _stream(test_workspace, chat_session, execution)
    async for event in stream:
        if event["event"] == "token":
            break
    await stream.aclose()
    assert len(await _files(db_session)) == 1
    (message,) = await _assistant(db_session, chat_session.id)
    assert message.status == "stopped"
    assert any(a.get("type") == "files_delivered" for a in message.activity)


@pytest.mark.asyncio
async def test_exception_path_with_content_keeps_files(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    outputs = RunOutputs([GeneratedFile("a.md", 3, b"hey")], [])
    _, chat_session, execution, _ = await _setup_run(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        test_user,
        outputs=outputs,
        graph=_Graph(raises=RuntimeError("boom")),
    )
    events = [e async for e in _stream(test_workspace, chat_session, execution)]
    assert events[-1]["event"] == "error"
    assert len(await _files(db_session)) == 1
    (message,) = await _assistant(db_session, chat_session.id)
    assert message.status == "failed"


@pytest.mark.asyncio
async def test_exception_path_without_activity_discards_the_row_and_the_files(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    outputs = RunOutputs([GeneratedFile("a.md", 3, b"hey")], [])
    _, chat_session, execution, storage = await _setup_run(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        test_user,
        outputs=outputs,
        graph=_Graph(raises=RuntimeError("boom"), quiet=True),
    )
    events = [e async for e in _stream(test_workspace, chat_session, execution)]
    assert events[-1]["event"] == "error"
    assert await _files(db_session) == []
    assert await _assistant(db_session, chat_session.id) == []
    assert storage.objects == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["busy", "composition", "format"])
async def test_busy_and_composition_paths_persist_nothing(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key, failure
):
    outputs = RunOutputs([GeneratedFile("a.md", 3, b"hey")], [])
    _, chat_session, execution, storage = await _setup_run(
        db_session, session_factory, test_workspace, monkeypatch, test_user, outputs=outputs
    )
    error = {
        "busy": SandboxBusy(5, "queue_full"),
        "composition": agent_runtime.CompositionError([]),
        "format": agent_runtime.UnsupportedOutputFormat("no"),
    }[failure]

    async def refuse(*args, **kwargs):
        raise error

    monkeypatch.setattr("app.services.agent_runtime.build_tools", refuse)
    events = [e async for e in _stream(test_workspace, chat_session, execution)]
    assert events[-1]["event"] == "error"
    assert await _files(db_session) == []
    assert storage.objects == {}
    assert _Outputs.collected == 0


@pytest.mark.asyncio
async def test_container_loss_emits_files_not_delivered(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key, caplog
):
    outputs = RunOutputs([], ["a.docx", "b.csv"])
    _, chat_session, execution, _ = await _setup_run(
        db_session, session_factory, test_workspace, monkeypatch, test_user, outputs=outputs
    )
    with caplog.at_level(logging.WARNING):
        events = [e async for e in _stream(test_workspace, chat_session, execution)]
    assert _file_events(events) == [
        {
            "type": "files_not_delivered",
            "files": [
                {"name": "a.docx", "reason": "container_lost"},
                {"name": "b.csv", "reason": "container_lost"},
            ],
        }
    ]
    assert await _files(db_session) == []
    (message,) = await _assistant(db_session, chat_session.id)
    assert any(a.get("type") == "files_not_delivered" for a in message.activity)
    assert "Sandbox lost; 2 announced files not delivered" in caplog.text


@pytest.mark.asyncio
async def test_one_storage_failure_does_not_lose_the_other_file(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    outputs = RunOutputs([GeneratedFile("a.md", 1, b"a"), GeneratedFile("b.md", 1, b"b")], [])
    _, chat_session, execution, storage = await _setup_run(
        db_session, session_factory, test_workspace, monkeypatch, test_user, outputs=outputs
    )
    storage.fail_upload_nth = 1
    events = [e async for e in _stream(test_workspace, chat_session, execution)]
    (row,) = await _files(db_session)
    assert row.filename == "b.md"
    by_type = {e["type"]: e for e in _file_events(events)}
    assert [f["filename"] for f in by_type["files_delivered"]["files"]] == ["b.md"]
    assert by_type["files_not_delivered"]["files"] == [{"name": "a.md", "reason": "storage_error"}]


@pytest.mark.asyncio
async def test_persist_generated_files_failures_are_reported(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key, caplog
):
    outputs = RunOutputs(
        [
            GeneratedFile("x.zip", 8, b"PK\x03\x04zzzz"),
            GeneratedFile("bad.md", 2, b"\xff\xfe"),
            GeneratedFile("ok.png", len(_PNG), _PNG),
        ],
        [],
    )
    _, chat_session, execution, _ = await _setup_run(
        db_session, session_factory, test_workspace, monkeypatch, test_user, outputs=outputs
    )
    with caplog.at_level(logging.WARNING):
        events = [e async for e in _stream(test_workspace, chat_session, execution)]
    not_delivered = next(e for e in _file_events(events) if e["type"] == "files_not_delivered")
    reasons = {f["name"]: f["reason"] for f in not_delivered["files"]}
    assert reasons == {"x.zip": "type_not_allowed", "bad.md": "invalid_file"}
    assert "x.zip" in caplog.text and "bad.md" in caplog.text


@pytest.mark.asyncio
async def test_exception_inside_delivery_is_contained(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key, caplog
):
    outputs = RunOutputs([GeneratedFile("a.md", 1, b"a"), GeneratedFile("b.md", 1, b"b")], [])
    _, chat_session, execution, _ = await _setup_run(
        db_session, session_factory, test_workspace, monkeypatch, test_user, outputs=outputs
    )

    async def explode(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr("app.services.agent_runtime.persist_generated_files", explode)
    with caplog.at_level(logging.ERROR):
        events = [e async for e in _stream(test_workspace, chat_session, execution)]
    assert events[-1]["event"] == "done"
    (not_delivered,) = _file_events(events)
    assert not_delivered["files"] == [
        {"name": "a.md", "reason": "storage_error"},
        {"name": "b.md", "reason": "storage_error"},
    ]
    assert any(r.levelno == logging.ERROR for r in caplog.records)


@pytest.mark.asyncio
async def test_no_files_emits_nothing(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    _, chat_session, execution, _ = await _setup_run(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        test_user,
        outputs=RunOutputs([], []),
    )
    events = [e async for e in _stream(test_workspace, chat_session, execution)]
    assert _file_events(events) == []
    assert events[-1]["event"] == "done"


@pytest.mark.asyncio
async def test_delivery_runs_at_most_once(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    outputs = RunOutputs([GeneratedFile("a.md", 1, b"a")], [])
    _, chat_session, execution, _ = await _setup_run(
        db_session, session_factory, test_workspace, monkeypatch, test_user, outputs=outputs
    )
    [e async for e in _stream(test_workspace, chat_session, execution)]
    assert _Outputs.collected == 1


@pytest.mark.asyncio
async def test_output_off_never_collects(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    outputs = RunOutputs([GeneratedFile("a.md", 1, b"a")], [])
    _, chat_session, execution, _ = await _setup_run(
        db_session,
        session_factory,
        test_workspace,
        monkeypatch,
        test_user,
        outputs=outputs,
        persist=False,
    )
    events = [e async for e in _stream(test_workspace, chat_session, execution)]
    assert _Outputs.collected == 0
    assert _file_events(events) == []


# -- Task 16c: activity redaction of image blocks ---------------------------- #

from langchain_core.messages import ToolMessage  # noqa: E402


class _ToolGraph:
    def __init__(self, output):
        self.output = output

    async def astream_events(self, payload, version, config=None):
        base = {"name": "read_file", "run_id": "r1", "parent_ids": [], "metadata": {}}
        yield {**base, "event": "on_tool_start", "data": {"input": {"path": "a.png"}}}
        yield {**base, "event": "on_tool_end", "data": {"output": self.output}}
        yield {
            "event": "on_chain_end",
            "name": "LangGraph",
            "parent_ids": [],
            "metadata": {},
            "data": {"output": {"messages": [AIMessage(content="ok")]}},
        }


async def _tool_end_results(db_session, session_factory, workspace, user, monkeypatch, output):
    _, chat_session, execution, _ = await _setup_run(
        db_session,
        session_factory,
        workspace,
        monkeypatch,
        user,
        outputs=RunOutputs([], []),
        graph=_ToolGraph(output),
    )
    events = [e async for e in _stream(workspace, chat_session, execution)]
    streamed = next(
        e["data"] for e in events if e["event"] == "activity" and e["data"]["type"] == "tool_end"
    )
    (message,) = await _assistant(db_session, chat_session.id)
    stored = next(a for a in message.activity if a["type"] == "tool_end")
    return streamed["result"], stored["result"]


@pytest.mark.asyncio
async def test_image_blocks_are_not_stored_in_activity(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    big = "A" * 100_000
    output = ToolMessage(
        content=[
            {"type": "text", "text": "image a.png 10x20"},
            {"type": "image", "base64": big, "mime_type": "image/jpeg"},
        ],
        tool_call_id="c1",
        name="read_file",
    )
    streamed, stored = await _tool_end_results(
        db_session, session_factory, test_workspace, test_user, monkeypatch, output
    )
    for result in (streamed, stored):
        assert big not in json.dumps(result)
        assert {"type": "image", "omitted": True, "mime_type": "image/jpeg"} in result
        assert {"type": "text", "text": "image a.png 10x20"} in result


@pytest.mark.asyncio
async def test_text_tool_output_is_unchanged_in_activity(
    db_session, session_factory, test_workspace, test_user, monkeypatch, encryption_key
):
    output = ToolMessage(content="plain text result", tool_call_id="c1", name="read_file")
    streamed, stored = await _tool_end_results(
        db_session, session_factory, test_workspace, test_user, monkeypatch, output
    )
    assert streamed == stored == agent_runtime._cap(output)


def test_activity_result_handles_plain_values_and_url_blocks():
    assert agent_runtime._activity_result("text") == "text"
    assert agent_runtime._activity_result({"a": 1}) == {"a": 1}
    blocks = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    assert agent_runtime._activity_result(blocks) == [
        {"type": "image", "omitted": True, "mime_type": "image/png"}
    ]


# -- Task 16d: the Playground router opts in --------------------------------- #


@pytest.mark.asyncio
async def test_playground_router_passes_file_features_true(
    client, auth_headers, test_workspace, db_session, monkeypatch
):
    _, chat_session, _ = await setup_agent(db_session, test_workspace)
    seen: list[dict] = []

    async def recorder(workspace_id, session_id, content, execution_id, **kwargs):
        seen.append(kwargs)
        yield {"event": "done", "data": {"usage": {}, "cost_usd": 0.0, "status": "completed"}}

    monkeypatch.setattr("app.routers.playground.stream_turn", recorder)
    url = f"/api/workspaces/{test_workspace.id}/playground/sessions/{chat_session.id}/chat"
    response = await client.post(url, json={"content": "hello"}, headers=auth_headers)
    assert response.status_code == 200
    assert seen and seen[0]["file_features"] is True
