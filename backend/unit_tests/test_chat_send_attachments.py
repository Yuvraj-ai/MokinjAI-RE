"""attachment_ids on the chat request and the 400 limit checks (chat image upload spec R6)."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.agent import Agent
from app.models.chat import ChatSession
from app.models.chat_file import ChatFile
from app.models.execution import Execution
from app.models.workspace import Workspace
from unit_tests.factories import build_model

FILES = {"media_upload": ["image"], "document_upload": True, "document_output": False}
FUTURE = datetime.now(timezone.utc) + timedelta(days=30)


@pytest.fixture
def base(test_workspace):
    return f"/api/workspaces/{test_workspace.id}/playground"


async def _make_agent(db, workspace_id, files=FILES, modalities=("text", "image"), name="Imager"):
    profile = build_model(workspace_id, name=f"m-{name}", input_modalities=list(modalities))
    db.add(profile)
    await db.flush()
    agent = Agent(
        workspace_id=workspace_id, name=name, llm_profile_id=profile.id, system_prompt="", params={},
        files=files,
    )
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return agent, profile


@pytest.fixture
async def setup(db_session, test_workspace):
    agent, profile = await _make_agent(db_session, test_workspace.id)
    session = ChatSession(workspace_id=test_workspace.id, agent_id=agent.id)
    db_session.add(session)
    await db_session.commit()
    await db_session.refresh(session)
    return agent, profile, session


async def _file(db, workspace_id, session_id, *, category="image", mime="image/png", size=100, **extra):
    values = dict(
        id=str(uuid.uuid4()),
        workspace_id=workspace_id,
        session_id=session_id,
        origin="chat_upload",
        category=category,
        filename="f",
        mime_type=mime,
        size=size,
        sha256="0" * 64,
        storage_key=f"chat-uploads/{workspace_id}/x",
        model_storage_key=f"chat-uploads/{workspace_id}/x.model" if category == "image" else None,
        expires_at=FUTURE,
    )
    values.update(extra)
    row = ChatFile(**values)
    db.add(row)
    await db.commit()
    return row


@pytest.fixture
def captured(monkeypatch):
    """Replace stream_turn in the router: the tests see router behaviour only."""
    calls = []

    async def fake(*args, **kwargs):
        calls.append((args, kwargs))
        yield {"event": "done", "data": {}}

    monkeypatch.setattr("app.routers.playground.stream_turn", fake)
    return calls


@pytest.fixture
def send(client, auth_headers, base):
    async def go(session_id, **body):
        body.setdefault("content", "hi")
        return await client.post(f"{base}/sessions/{session_id}/chat", json=body, headers=auth_headers)

    return go


async def test_empty_content_allowed_with_attachments(send, setup, db_session, test_workspace, captured):
    _, _, session = setup
    row = await _file(db_session, test_workspace.id, session.id)
    assert (await send(session.id, content="", attachment_ids=[row.id])).status_code == 200
    row2 = await _file(db_session, test_workspace.id, session.id)
    assert (await send(session.id, content="   ", attachment_ids=[row2.id])).status_code == 200
    assert (await send(session.id, content="   ")).status_code == 422
    assert (await send(session.id, content="", attachment_ids=[])).status_code == 422


async def test_absurd_attachment_ids_are_422_and_21_to_100_stay_400(send, setup):
    _, _, session = setup
    assert (await send(session.id, attachment_ids=[str(i) for i in range(101)])).status_code == 422
    assert (await send(session.id, attachment_ids=["x" * 65])).status_code == 422
    res = await send(session.id, attachment_ids=[str(i) for i in range(100)])
    assert res.status_code == 400
    assert res.json() == {"detail": "too_many_attachments"}


async def test_eleven_images_is_too_many_attachments(send, setup, db_session, test_workspace, captured):
    _, _, session = setup
    ids = [(await _file(db_session, test_workspace.id, session.id)).id for _ in range(11)]
    res = await send(session.id, attachment_ids=ids)
    assert res.status_code == 400 and res.json() == {"detail": "too_many_attachments"}


async def test_eleven_documents_is_too_many_attachments(send, setup, db_session, test_workspace, captured):
    _, _, session = setup
    ids = [
        (await _file(db_session, test_workspace.id, session.id, category="document", mime="application/pdf")).id
        for _ in range(11)
    ]
    res = await send(session.id, attachment_ids=ids)
    assert res.status_code == 400 and res.json() == {"detail": "too_many_attachments"}


async def test_ten_images_plus_ten_documents_passes(send, setup, db_session, test_workspace, captured):
    _, _, session = setup
    ids = [(await _file(db_session, test_workspace.id, session.id)).id for _ in range(10)]
    ids += [
        (await _file(db_session, test_workspace.id, session.id, category="document", mime="application/pdf")).id
        for _ in range(10)
    ]
    res = await send(session.id, attachment_ids=ids)
    assert res.status_code == 200, res.text


async def test_twenty_one_ids_and_duplicates_fail_before_any_query(
    send, setup, db_session, test_workspace, monkeypatch, captured
):
    _, _, session = setup
    row = await _file(db_session, test_workspace.id, session.id)

    async def fail(*args, **kwargs):
        raise AssertionError("a file query ran")

    monkeypatch.setattr("app.services.chat_files.prepare_attachments", fail)
    monkeypatch.setattr("app.routers.playground.prepare_attachments", fail)
    for ids in ([str(i) for i in range(21)], [row.id, row.id]):
        res = await send(session.id, attachment_ids=ids)
        assert res.status_code == 400 and res.json() == {"detail": "too_many_attachments"}


@pytest.mark.parametrize(
    "category,mime,cap",
    [
        ("document", "application/pdf", "CHAT_DOCUMENT_MAX_BYTES_PDF"),
        ("document", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "CHAT_DOCUMENT_MAX_BYTES_OOXML"),
        ("document", "text/csv", "CHAT_DOCUMENT_MAX_BYTES_TEXT"),
        ("image", "image/png", "IMAGE_MAX_BYTES"),
    ],
)
async def test_per_type_size_caps_at_send(send, setup, db_session, test_workspace, captured, category, mime, cap):
    _, _, session = setup
    over = getattr(get_settings(), cap) + 1
    row = await _file(db_session, test_workspace.id, session.id, category=category, mime=mime, size=over)
    res = await send(session.id, attachment_ids=[row.id])
    assert res.status_code == 400 and res.json() == {"detail": "file_too_large"}


async def test_settings_change_the_limits_without_code(
    send, setup, db_session, test_workspace, captured, monkeypatch
):
    _, _, session = setup
    settings = get_settings()
    monkeypatch.setattr(settings, "IMAGE_MAX_PER_MESSAGE", 2)
    ids = [(await _file(db_session, test_workspace.id, session.id)).id for _ in range(3)]
    assert (await send(session.id, attachment_ids=ids)).status_code == 400
    assert (await send(session.id, attachment_ids=ids[:2])).status_code == 200
    monkeypatch.setattr(settings, "CHAT_DOCUMENT_MAX_PER_MESSAGE", 1)
    docs = [
        (await _file(db_session, test_workspace.id, session.id, category="document", mime="text/csv")).id
        for _ in range(2)
    ]
    assert (await send(session.id, attachment_ids=docs)).status_code == 400
    monkeypatch.setattr(settings, "IMAGE_MAX_BYTES", 50)
    big = await _file(db_session, test_workspace.id, session.id, size=100)
    res = await send(session.id, attachment_ids=[big.id])
    assert res.json() == {"detail": "file_too_large"}


async def test_unknown_foreign_and_linked_ids_are_attachment_not_found(
    send, setup, db_session, test_workspace, test_user, captured
):
    agent, _, session = setup
    other_session = ChatSession(workspace_id=test_workspace.id, agent_id=agent.id)
    other_ws = Workspace(name="Other", owner_id=test_user.id)
    db_session.add_all([other_session, other_ws])
    await db_session.commit()
    now = datetime.now(timezone.utc)
    ids = [
        "does-not-exist",
        (await _file(db_session, test_workspace.id, other_session.id)).id,
        (await _file(db_session, other_ws.id, session.id)).id,
        (await _file(db_session, test_workspace.id, session.id, message_id=await _a_message(db_session, session))).id,
        (await _file(db_session, test_workspace.id, session.id, expires_at=now - timedelta(days=1))).id,
        (await _file(db_session, test_workspace.id, session.id, deleted_at=now)).id,
        (await _file(db_session, test_workspace.id, session.id, purged_at=now)).id,
    ]
    bodies = set()
    for file_id in ids:
        res = await send(session.id, attachment_ids=[file_id])
        assert res.status_code == 400, file_id
        bodies.add(res.text)
    assert len(bodies) == 1
    assert "attachment_not_found" in bodies.pop()


async def _a_message(db, session):
    from app.models.chat import ChatMessage

    message = ChatMessage(session_id=session.id, role="user", content="earlier")
    db.add(message)
    await db.commit()
    return message.id


async def test_switch_and_model_are_checked_again_at_send(
    send, setup, db_session, test_workspace, captured
):
    agent, profile, session = setup
    image = await _file(db_session, test_workspace.id, session.id)
    doc = await _file(db_session, test_workspace.id, session.id, category="document", mime="text/csv")
    agent.files = {"document_upload": True}
    await db_session.commit()
    res = await send(session.id, attachment_ids=[image.id])
    assert res.json() == {"detail": "media_upload_off"}
    agent.files = FILES
    profile.input_modalities = ["text"]
    await db_session.commit()
    res = await send(session.id, attachment_ids=[image.id])
    assert res.json() == {"detail": "media_type_not_supported"}
    agent.files = {"media_upload": ["image"]}
    await db_session.commit()
    res = await send(session.id, attachment_ids=[doc.id])
    assert res.json() == {"detail": "document_upload_off"}


async def test_input_data_records_ids_not_bytes(
    send, setup, db_session, test_workspace, session_factory, captured
):
    _, _, session = setup
    row = await _file(db_session, test_workspace.id, session.id)
    assert (await send(session.id, content="look", attachment_ids=[row.id])).status_code == 200
    assert (await send(session.id, content="plain")).status_code == 200
    async with session_factory() as db:
        executions = (await db.execute(select(Execution).order_by(Execution.started_at))).scalars().all()
    assert executions[0].input_data == {
        "content": "look", "output_format": "markdown", "attachment_ids": [row.id],
    }
    assert "attachment_ids" not in executions[1].input_data


async def test_no_attachment_ids_behaves_as_before(send, setup, captured):
    _, _, session = setup
    res = await send(session.id, content="hi")
    assert res.status_code == 200
    (call,) = captured
    assert call[1].get("attachment_ids", ()) in ((), [])
