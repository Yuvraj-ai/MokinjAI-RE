"""stream_turn links attachments with the user message (chat image upload spec R7)."""
import asyncio

import pytest
from sqlalchemy import select

from app.models.chat import ChatMessage
from app.models.chat_file import ChatFile
from app.models.execution import Execution
from app.services import agent_runtime
from app.services.chat_files import link_attachments
from app.services.sandbox.budget import SandboxBusy
from app.utils.errors import BadRequestException
from unit_tests.file_tools_helpers import Capture, encryption_key, install_runtime, setup_agent  # noqa: F401
from unit_tests.image_runtime_helpers import (
    IMAGE_FILES,
    IMAGE_PROFILE,
    add_chat_file,
    all_messages,
    use_storage,
    user_messages,
)


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _setup(db_session, session_factory, workspace, monkeypatch, memory_storage, **kw):
    kw.setdefault("files", IMAGE_FILES)
    kw.setdefault("profile_fields", IMAGE_PROFILE)
    agent, chat_session, execution = await setup_agent(db_session, workspace, **kw)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    use_storage(monkeypatch, memory_storage)
    return agent, chat_session, execution, capture


async def _turn(workspace, chat_session, execution, ids=(), content="look", file_features=True):
    kwargs = {"file_features": True} if file_features else {}
    return [
        event
        async for event in agent_runtime.stream_turn(
            workspace.id, chat_session.id, content, execution.id, attachment_ids=list(ids), **kwargs
        )
    ]


async def test_link_is_atomic_with_the_user_message(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    rows = [await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id) for _ in range(2)]
    events = await _turn(test_workspace, chat_session, execution, [r.id for r in rows])
    assert events[-1]["event"] == "done"
    (user,) = await user_messages(db_session, chat_session.id)
    for row in rows:
        await db_session.refresh(row)
        assert row.message_id == user.id


async def test_failed_turn_before_commit_leaves_ids_linkable(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)
    original = agent_runtime.link_attachments

    async def refuse(*args, **kwargs):
        raise BadRequestException("attachment_not_found")

    monkeypatch.setattr(agent_runtime, "link_attachments", refuse)
    events = await _turn(test_workspace, chat_session, execution, [row.id])
    assert events[-1]["event"] == "error"
    assert await all_messages(db_session, chat_session.id) == []
    await db_session.refresh(row)
    assert row.message_id is None
    monkeypatch.setattr(agent_runtime, "link_attachments", original)
    second = Execution(workspace_id=test_workspace.id, agent_id=chat_session.agent_id, status="running", trigger_type="chat", input_data={})
    db_session.add(second)
    await db_session.commit()
    events = await _turn(test_workspace, chat_session, second, [row.id])
    assert events[-1]["event"] == "done"
    await db_session.refresh(row)
    assert row.message_id is not None


async def test_error_event_carries_the_bare_code(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)

    async def refuse(*args, **kwargs):
        raise BadRequestException("attachment_not_found")

    monkeypatch.setattr(agent_runtime, "link_attachments", refuse)
    events = await _turn(test_workspace, chat_session, execution, [row.id])
    assert events[-1] == {
        "event": "error",
        "data": {"detail": "attachment_not_found", "code": "attachment_not_found"},
    }
    await db_session.refresh(execution)
    assert execution.status == "failed"
    assert await all_messages(db_session, chat_session.id) == []


async def test_other_exceptions_keep_the_generic_error_path(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)

    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(agent_runtime, "build_tools", boom)
    events = await _turn(test_workspace, chat_session, execution)
    assert events[-1]["event"] == "error"
    assert "boom" in events[-1]["data"]["detail"]
    assert "code" not in events[-1]["data"]


async def test_second_send_of_linked_ids_is_attachment_not_found(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)
    await _turn(test_workspace, chat_session, execution, [row.id])
    second = Execution(workspace_id=test_workspace.id, agent_id=chat_session.agent_id, status="running", trigger_type="chat", input_data={})
    db_session.add(second)
    await db_session.commit()
    events = await _turn(test_workspace, chat_session, second, [row.id])
    assert events[-1]["data"] == {"detail": "attachment_not_found", "code": "attachment_not_found"}
    assert len(await user_messages(db_session, chat_session.id)) == 1


async def test_race_on_switches_stores_nothing(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    agent, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)
    agent.files = None
    await db_session.commit()
    events = await _turn(test_workspace, chat_session, execution, [row.id])
    assert events[-1]["data"]["detail"] == "media_upload_off"
    assert await all_messages(db_session, chat_session.id) == []
    await db_session.refresh(row)
    assert row.message_id is None


async def test_race_on_model_swap_stores_nothing(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    agent, chat_session, execution, _ = await _setup(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage,
        profile_fields={"input_modalities": ["text"]},
    )
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)
    events = await _turn(test_workspace, chat_session, execution, [row.id])
    assert events[-1]["data"]["detail"] == "media_type_not_supported"
    assert await all_messages(db_session, chat_session.id) == []
    await db_session.refresh(row)
    assert row.message_id is None


async def test_sandbox_busy_refusal_unlinks_the_files_and_a_retry_succeeds(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    doc = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document")
    original = agent_runtime.build_tools

    async def busy(*args, **kwargs):
        raise SandboxBusy(5, "queue_full")

    monkeypatch.setattr(agent_runtime, "build_tools", busy)
    events = await _turn(test_workspace, chat_session, execution, [doc.id])
    assert events[-1]["event"] == "error"
    assert events[-1]["data"]["code"] == "sandbox_busy"
    assert await all_messages(db_session, chat_session.id) == []
    await db_session.refresh(doc)
    assert doc.message_id is None
    monkeypatch.setattr(agent_runtime, "build_tools", original)
    second = Execution(workspace_id=test_workspace.id, agent_id=chat_session.agent_id, status="running", trigger_type="chat", input_data={})
    db_session.add(second)
    await db_session.commit()
    events = await _turn(test_workspace, chat_session, second, [doc.id])
    assert events[-1]["event"] == "done"
    await db_session.refresh(doc)
    assert doc.message_id is not None
    assert len(await user_messages(db_session, chat_session.id)) == 1


async def test_composition_failure_after_the_commit_keeps_the_files_linked(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    """The message is stored with its attachments; a retry names them and is refused, so
    the client clears its strip for any error that arrives after the `message` event."""
    _, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)

    async def fail(*args, **kwargs):
        raise agent_runtime.CompositionError([])

    monkeypatch.setattr(agent_runtime, "build_tools", fail)
    events = await _turn(test_workspace, chat_session, execution, [row.id])
    assert [e["event"] for e in events] == ["message", "error"]
    await db_session.refresh(row)
    (user,) = await user_messages(db_session, chat_session.id)
    assert row.message_id == user.id


async def test_without_file_features_attachment_ids_are_ignored(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)
    statements = []

    from sqlalchemy import event

    engine = db_session.get_bind()
    sync_engine = engine.sync_engine if hasattr(engine, "sync_engine") else engine

    def spy(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(sync_engine, "before_cursor_execute", spy)
    try:
        events = await _turn(test_workspace, chat_session, execution, [row.id], file_features=False)
    finally:
        event.remove(sync_engine, "before_cursor_execute", spy)
    assert events[-1]["event"] == "done"
    await db_session.refresh(row)
    assert row.message_id is None
    assert not any("chat_files" in s for s in statements)
    assert memory_storage.downloads == []


async def test_two_concurrent_links_of_the_same_ids_link_exactly_once(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, _, _ = await _setup(db_session, session_factory, test_workspace, monkeypatch, memory_storage)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)

    async def attempt(label):
        async with session_factory() as db:
            message = ChatMessage(session_id=chat_session.id, role="user", content=label)
            db.add(message)
            await db.flush()
            try:
                await link_attachments(
                    db, workspace_id=test_workspace.id, session_id=chat_session.id,
                    message_id=message.id, ids=[row.id],
                )
                await asyncio.sleep(0.2)  # hold the row lock while the other one waits
                await db.commit()
                return "linked"
            except BadRequestException:
                await db.rollback()
                return "refused"

    results = await asyncio.gather(attempt("a"), attempt("b"))
    assert sorted(results) == ["linked", "refused"]
