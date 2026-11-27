"""OpenUI repair endpoint: one model call, raw statements stored, content untouched."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from sqlalchemy import select, update

from app.models.agent import Agent
from app.models.chat import ChatMessage, ChatSession
from app.models.execution import Execution
from app.models.workspace import Workspace
from app.services import openui_repair
from app.services.output_formats import openui_prompt
from unit_tests.factories import build_model
from unit_tests.fakes import ScriptedChatModel

STATEMENTS = 'card = Card("Fixed")'
USAGE = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}


async def _make(db_session, workspace_id: str):
    profile = build_model(
        workspace_id, name="P", provider="custom", model_id="m-repair",
        base_url="https://llm.example/v1", context_window=256_000,
        compaction_at_tokens=200_000, input_price_per_million=1,
        output_price_per_million=2,
    )
    db_session.add(profile)
    await db_session.flush()
    agent = Agent(
        workspace_id=workspace_id, name="A", llm_profile_id=profile.id,
        system_prompt="x", params={},
    )
    db_session.add(agent)
    await db_session.flush()
    chat = ChatSession(workspace_id=workspace_id, agent_id=agent.id)
    db_session.add(chat)
    await db_session.commit()
    return agent, chat


async def _message(db_session, chat, **overrides):
    values = dict(
        session_id=chat.id, role="assistant", content='root = Stack([card])',
        status="completed", output_format="openui",
    )
    values.update(overrides)
    row = ChatMessage(**values)
    db_session.add(row)
    await db_session.commit()
    await db_session.refresh(row)
    return row


def _url(workspace_id: str, message_id: str) -> str:
    return f"/api/workspaces/{workspace_id}/playground/messages/{message_id}/openui-repair"


class _Calls(list):
    install = None


@pytest.fixture
def model_calls(monkeypatch):
    calls = _Calls()

    def install(script=None, delay: float = 0):
        class Counting(ScriptedChatModel):
            async def ainvoke(self, messages, *args, **kwargs):
                calls.append(messages)
                if delay:
                    await asyncio.sleep(delay)
                return await super().ainvoke(messages, *args, **kwargs)

        model = Counting(
            script=script
            if script is not None
            else [AIMessage(content=STATEMENTS, usage_metadata=USAGE)]
        )
        monkeypatch.setattr(openui_repair, "build_chat_model", lambda *a, **k: model)

    calls.install = install
    install()
    return calls


@pytest.mark.asyncio
async def test_repair_returns_statements_and_records_a_run(
    client, auth_headers, test_workspace, db_session, model_calls
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)

    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": ["card is undefined"]},
        headers=auth_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["attempts"] == 1
    assert body["status"] == "returned"
    assert body["statements"] == STATEMENTS
    assert body["error"] is None
    assert len(model_calls) == 1

    execution = (await db_session.execute(select(Execution))).scalar_one()
    assert execution.id == body["execution_id"]
    assert execution.trigger_type == "openui_repair"
    assert execution.status == "completed"
    assert execution.input_data["message_id"] == msg.id
    assert execution.input_data["kind"] == "openui_repair"
    assert execution.input_data["session_id"] == chat.id
    assert execution.token_usage["input_tokens"] == 10
    assert execution.token_usage["output_tokens"] == 5
    assert execution.provider == "custom"
    assert execution.model_id == "m-repair"

    await db_session.refresh(msg)
    assert msg.content == "root = Stack([card])"
    assert msg.openui_repair["status"] == "returned"


def test_build_repair_messages_keeps_issues_out_of_the_system_message():
    issues = [f"issue-{i}-" + "x" * 400 for i in range(60)]
    messages = openui_repair.build_repair_messages("root = Stack([])", issues)

    system, user = messages
    assert isinstance(system, SystemMessage) and isinstance(user, HumanMessage)
    assert openui_prompt() in system.content
    assert "issue-0-" not in system.content
    assert "root = Stack([])" in user.content
    assert "issue-0-" in user.content
    assert "issue-49-" in user.content
    assert "issue-50-" not in user.content
    first_issue = next(
        line for line in user.content.splitlines() if line.startswith("- issue-0-")
    )
    assert len(first_issue) == 2 + 300


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"role": "user"},
        {"output_format": "markdown"},
        {"status": "stopped"},
        {"content": "x" * 200_001},
    ],
)
async def test_unrepairable_messages_are_refused(
    client, auth_headers, test_workspace, db_session, model_calls, overrides
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat, **overrides)
    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "not_repairable"
    assert model_calls == []


@pytest.mark.asyncio
async def test_message_in_another_workspace_is_not_found(
    client, auth_headers, test_workspace, test_user, db_session, model_calls
):
    other = Workspace(name="Other", owner_id=test_user.id)
    db_session.add(other)
    await db_session.commit()
    _, chat = await _make(db_session, other.id)
    msg = await _message(db_session, chat)
    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    assert response.status_code == 404
    assert model_calls == []


@pytest.mark.asyncio
async def test_viewer_cannot_repair(
    client, viewer_headers, test_workspace, db_session, model_calls
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)
    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=viewer_headers
    )
    assert response.status_code == 403
    assert model_calls == []


@pytest.mark.asyncio
async def test_attempts_are_capped_at_three(
    client, auth_headers, test_workspace, db_session, model_calls
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(
        db_session, chat,
        openui_repair={"attempts": 3, "status": "failed", "statements": None,
                       "error": "boom", "execution_id": "e"},
    )
    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "repair_attempts_exhausted"
    assert model_calls == []


async def _running(db_session, workspace_id, chat, msg, age_seconds):
    execution = Execution(
        workspace_id=workspace_id, agent_id=chat.agent_id, status="running",
        trigger_type="openui_repair", input_data={"kind": "openui_repair"},
        started_at=datetime.now(timezone.utc) - timedelta(seconds=age_seconds),
    )
    db_session.add(execution)
    await db_session.flush()
    msg.openui_repair = {"attempts": 1, "status": "running", "statements": None,
                         "error": None, "execution_id": execution.id}
    await db_session.commit()
    return execution


@pytest.mark.asyncio
async def test_a_fresh_running_attempt_blocks_a_new_one(
    client, auth_headers, test_workspace, db_session, model_calls
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)
    await _running(db_session, test_workspace.id, chat, msg, 10)
    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "repair_in_progress"
    assert model_calls == []


@pytest.mark.asyncio
async def test_a_stale_running_attempt_does_not_block(
    client, auth_headers, test_workspace, db_session, model_calls
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)
    old = await _running(db_session, test_workspace.id, chat, msg, 121)
    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    assert response.status_code == 200
    assert response.json()["attempts"] == 2
    await db_session.refresh(old)
    assert old.status == "failed"
    assert len(model_calls) == 1


@pytest.mark.asyncio
async def test_a_model_error_is_stored_as_a_failed_attempt(
    client, auth_headers, test_workspace, db_session, monkeypatch
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)

    class Boom(ScriptedChatModel):
        async def ainvoke(self, *args, **kwargs):
            raise RuntimeError("provider down")

    monkeypatch.setattr(
        openui_repair, "build_chat_model", lambda *a, **k: Boom(script=[])
    )
    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert "provider down" in body["error"]
    assert body["attempts"] == 1
    execution = (await db_session.execute(select(Execution))).scalar_one()
    assert execution.status == "failed"


@pytest.mark.asyncio
async def test_two_simultaneous_requests_make_one_model_call(
    client, auth_headers, test_workspace, db_session, model_calls
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)
    model_calls.install(
        [AIMessage(content=STATEMENTS, usage_metadata=USAGE)], delay=0.5
    )

    async def fire():
        return await client.post(
            _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
        )

    first, second = await asyncio.gather(fire(), fire())

    assert sorted([first.status_code, second.status_code]) == [200, 409]
    loser = first if first.status_code == 409 else second
    assert loser.json()["detail"] == "repair_in_progress"
    assert len(model_calls) == 1


@pytest.mark.asyncio
async def test_a_failed_call_leaves_usage_and_cost_empty(
    client, auth_headers, test_workspace, db_session, monkeypatch
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)

    class Boom(ScriptedChatModel):
        async def ainvoke(self, *args, **kwargs):
            raise RuntimeError("provider down")

    monkeypatch.setattr(
        openui_repair, "build_chat_model", lambda *a, **k: Boom(script=[])
    )
    await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    execution = (await db_session.execute(select(Execution))).scalar_one()
    assert execution.token_usage is None
    assert execution.cost_usd is None


@pytest.mark.asyncio
async def test_a_reply_without_usage_leaves_usage_and_cost_empty(
    client, auth_headers, test_workspace, db_session, model_calls
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)
    model_calls.install([AIMessage(content=STATEMENTS)])
    response = await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    assert response.json()["status"] == "returned"
    execution = (await db_session.execute(select(Execution))).scalar_one()
    assert execution.status == "completed"
    assert execution.token_usage is None
    assert execution.cost_usd is None


@pytest.mark.asyncio
async def test_a_late_attempt_does_not_overwrite_a_newer_one(
    client, auth_headers, test_workspace, db_session, monkeypatch
):
    _, chat = await _make(db_session, test_workspace.id)
    msg = await _message(db_session, chat)
    newer = {"attempts": 2, "status": "running", "statements": None,
             "error": None, "execution_id": "newer-execution"}

    class Superseded(ScriptedChatModel):
        async def ainvoke(self, *args, **kwargs):
            await db_session.execute(
                update(ChatMessage).where(ChatMessage.id == msg.id).values(openui_repair=newer)
            )
            await db_session.commit()
            return AIMessage(content=STATEMENTS, usage_metadata=USAGE)

    monkeypatch.setattr(
        openui_repair, "build_chat_model", lambda *a, **k: Superseded(script=[])
    )
    await client.post(
        _url(test_workspace.id, msg.id), json={"issues": []}, headers=auth_headers
    )
    await db_session.refresh(msg)
    assert msg.openui_repair == newer
    execution = (await db_session.execute(select(Execution))).scalar_one()
    assert execution.status == "completed"
