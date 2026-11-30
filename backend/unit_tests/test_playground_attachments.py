"""Chat files listed on each message of a session (previews spec R1)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import event

from app.models.agent import Agent
from app.models.chat import ChatMessage, ChatSession
from app.models.chat_file import ChatFile
from app.models.workspace import Workspace
from app.schemas.chat_file import ChatFileResponse

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
_counter = {"n": 0}


async def _agent(db, workspace_id: str) -> Agent:
    agent = Agent(
        workspace_id=workspace_id, name="Helper", llm_profile_id=None,
        system_prompt="", params={},
    )
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return agent


async def _session(db, workspace_id: str, agent: Agent, created_by=None) -> ChatSession:
    row = ChatSession(
        workspace_id=workspace_id, agent_id=agent.id, title="t", created_by=created_by
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def _message(db, session_id: str, role: str, content: str = "x") -> ChatMessage:
    row = ChatMessage(session_id=session_id, role=role, content=content)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def _file(db, workspace_id, session_id, message_id, **overrides) -> ChatFile:
    _counter["n"] += 1
    i = _counter["n"]
    values = dict(
        workspace_id=workspace_id,
        session_id=session_id,
        message_id=message_id,
        origin="chat_upload",
        category="document",
        filename=f"f{i}.pdf",
        mime_type="application/pdf",
        size=10,
        sha256="0" * 64,
        storage_key=f"chat-uploads/{workspace_id}/f{i}",
        created_at=BASE + timedelta(seconds=i),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    values.update(overrides)
    row = ChatFile(**values)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


def _url(ws, sid) -> str:
    return f"/api/workspaces/{ws}/playground/sessions/{sid}"


@pytest.fixture
async def setup(db_session, test_workspace):
    agent = await _agent(db_session, test_workspace.id)
    session = await _session(db_session, test_workspace.id, agent)
    return test_workspace.id, session.id


async def test_message_without_files_has_empty_attachments(
    client, auth_headers, db_session, setup
):
    ws, sid = setup
    await _message(db_session, sid, "user")
    await _message(db_session, sid, "assistant")
    body = (await client.get(_url(ws, sid), headers=auth_headers)).json()
    assert [m["attachments"] for m in body["messages"]] == [[], []]


async def test_user_and_assistant_attachments_belong_to_their_message(
    client, auth_headers, db_session, setup
):
    ws, sid = setup
    user = await _message(db_session, sid, "user")
    assistant = await _message(db_session, sid, "assistant")
    a = await _file(db_session, ws, sid, user.id)
    b = await _file(db_session, ws, sid, user.id)
    c = await _file(
        db_session, ws, sid, assistant.id, origin="generated", mime_type=XLSX,
        filename="out.xlsx",
    )
    body = (await client.get(_url(ws, sid), headers=auth_headers)).json()
    first, second = body["messages"]
    assert [f["id"] for f in first["attachments"]] == [a.id, b.id]
    assert [f["id"] for f in second["attachments"]] == [c.id]


async def test_ties_on_created_at_order_by_filename(
    client, auth_headers, db_session, setup
):
    ws, sid = setup
    msg = await _message(db_session, sid, "assistant")
    await _file(db_session, ws, sid, msg.id, filename="b.csv", created_at=BASE)
    await _file(db_session, ws, sid, msg.id, filename="a.csv", created_at=BASE)
    body = (await client.get(_url(ws, sid), headers=auth_headers)).json()
    assert [f["filename"] for f in body["messages"][0]["attachments"]] == ["a.csv", "b.csv"]


async def test_attachment_fields_match_chat_file_response(
    client, auth_headers, db_session, setup
):
    ws, sid = setup
    msg = await _message(db_session, sid, "assistant")
    await _file(
        db_session, ws, sid, msg.id, origin="generated", mime_type=XLSX, filename="o.xlsx"
    )
    body = (await client.get(_url(ws, sid), headers=auth_headers)).json()
    item = body["messages"][0]["attachments"][0]
    assert set(item) == set(ChatFileResponse.model_fields)
    assert item["previewable"] == "table"
    assert item["status"] == "active"


async def test_expired_and_deleted_files_are_listed_with_status(
    client, auth_headers, db_session, setup
):
    ws, sid = setup
    msg = await _message(db_session, sid, "assistant")
    await _file(
        db_session, ws, sid, msg.id, filename="old.pdf",
        expires_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    await _file(
        db_session, ws, sid, msg.id, filename="gone.pdf",
        deleted_at=datetime.now(timezone.utc),
    )
    body = (await client.get(_url(ws, sid), headers=auth_headers)).json()
    statuses = {f["filename"]: f["status"] for f in body["messages"][0]["attachments"]}
    assert statuses == {"old.pdf": "expired", "gone.pdf": "deleted"}


async def test_unlinked_upload_is_not_listed(client, auth_headers, db_session, setup):
    ws, sid = setup
    msg = await _message(db_session, sid, "user")
    await _file(db_session, ws, sid, None)
    body = (await client.get(_url(ws, sid), headers=auth_headers)).json()
    assert body["messages"][0]["id"] == msg.id
    assert body["messages"][0]["attachments"] == []


async def test_other_session_and_other_workspace_files_are_not_listed(
    client, auth_headers, db_session, setup, test_workspace, test_user
):
    ws, sid = setup
    await _message(db_session, sid, "assistant")
    agent = await db_session.get(Agent, (await db_session.get(ChatSession, sid)).agent_id)
    other_session = await _session(db_session, ws, agent)
    other_msg = await _message(db_session, other_session.id, "assistant")
    await _file(db_session, ws, other_session.id, other_msg.id)

    other_ws = Workspace(name="Other", owner_id=test_user.id)
    db_session.add(other_ws)
    await db_session.commit()
    foreign_agent = await _agent(db_session, other_ws.id)
    foreign_session = await _session(db_session, other_ws.id, foreign_agent)
    foreign_msg = await _message(db_session, foreign_session.id, "assistant")
    await _file(db_session, other_ws.id, foreign_session.id, foreign_msg.id)

    body = (await client.get(_url(ws, sid), headers=auth_headers)).json()
    assert body["messages"][0]["attachments"] == []


async def _statements(engine, client, headers, url) -> list[str]:
    seen: list[str] = []

    def record(conn, cursor, statement, *_args):
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        res = await client.get(url, headers=headers)
        assert res.status_code == 200
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    return seen


async def test_attachment_query_count_does_not_grow_with_messages(
    client, auth_headers, db_session, test_workspace, engine
):
    ws = test_workspace.id
    agent = await _agent(db_session, ws)
    small = await _session(db_session, ws, agent)
    big = await _session(db_session, ws, agent)
    msg = await _message(db_session, small.id, "assistant")
    await _file(db_session, ws, small.id, msg.id)
    for _ in range(6):
        msg = await _message(db_session, big.id, "assistant")
        await _file(db_session, ws, big.id, msg.id)

    one = await _statements(engine, client, auth_headers, _url(ws, small.id))
    six = await _statements(engine, client, auth_headers, _url(ws, big.id))
    assert len(one) == len(six)
    for statements in (one, six):
        assert sum("FROM chat_files" in s for s in statements) == 1


def test_public_router_untouched_by_previews():
    text = (Path(__file__).resolve().parents[1] / "app" / "routers" / "public.py").read_text()
    assert "attachments" not in text
    assert "ChatFileResponse" not in text
