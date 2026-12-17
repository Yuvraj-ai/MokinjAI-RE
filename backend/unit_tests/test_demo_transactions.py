"""Demo review regressions: charging, entry rollback, limits and named seeding."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.config import get_settings
from app.models.chat import ChatMessage, ChatSession
from app.models.execution import Execution
from app.models.llm_profile import LlmProfile
from app.models.llm_provider import LlmProviderConnection
from app.models.storage_purge import StoragePurge
from app.models.user import User
from app.models.workspace import Workspace
from app.services import demo_workspace
from app.services.sessions import add_session, new_refresh_token
from app.services.storage import StorageError
from app.services.storage.filesystem import FilesystemStorage
from app.services.model_catalog import CatalogEntry


TWO_MODELS = [
    {
        "name": "Demo Gemma",
        "provider": "openrouter",
        "model_id": "google/gemma-4-31b-it:free",
        "api_key": "test-model-a",
    },
    {
        "name": "Demo Particle",
        "provider": "openrouter",
        "model_id": "particle-ai/particle-1:free",
        "api_key": "test-model-b",
    },
]
EXTRA_MODEL = {
    "name": "Nemotron 3 Ultra",
    "provider": "custom",
    "model_id": "am/nemotron-3-ultra-550b-a55b",
    "base_url": "https://anymodel.org/v1/",
    "api_key": "test-extra-model",
    "context_window": 1_000_000,
}
CATALOG = {
    "google/gemma-4-31b-it:free": CatalogEntry(
        None, 262_144, 32_768, 0, 0, None, True, image_input=True, reasoning=True
    ),
    "particle-ai/particle-1:free": CatalogEntry(
        None, 1_048_576, 943_718, 0, 0, None, True, image_input=True, reasoning=True
    ),
}


def _configure_live(monkeypatch, tmp_path, *, models=None, extra=None, catalog=None):
    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_ENABLED", True)
    monkeypatch.setattr(settings, "SANDBOX_BACKEND", "docker")
    monkeypatch.setattr(settings, "DEMO_MODELS", SecretStr(json_dumps(models or TWO_MODELS)))
    monkeypatch.setattr(settings, "DEMO_EXTRA_MODEL", SecretStr(json_dumps(extra) if extra else ""))
    monkeypatch.setattr(settings, "LLM_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(
        demo_workspace,
        "load_openrouter",
        AsyncMock(return_value=CATALOG if catalog is None else catalog),
    )
    storage = FilesystemStorage(tmp_path)
    from app.routers import files

    monkeypatch.setattr(demo_workspace, "get_storage", lambda: storage)
    monkeypatch.setattr(files, "get_storage", lambda: storage)
    return storage


def json_dumps(value):
    import json

    return json.dumps(value)


async def _enter(client):
    response = await client.post("/api/auth/demo")
    assert response.status_code == 200, response.text
    tokens = response.json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    workspaces = (await client.get("/api/workspaces", headers=headers)).json()
    return tokens, headers, tokens["user"], f"/api/workspaces/{workspaces[0]['id']}"


async def test_live_demo_seeding_binds_each_agent_by_name_and_honours_explicit_metadata(
    client, monkeypatch, tmp_path
):
    models = [dict(TWO_MODELS[0]), dict(TWO_MODELS[1])]
    models[0].update(
        {
            "context_window": 300_000,
            "input_price_per_million": 1.5,
            "output_price_per_million": 2.5,
        }
    )
    _configure_live(monkeypatch, tmp_path, models=models, extra=EXTRA_MODEL)
    tokens, headers, user, base = await _enter(client)
    assert tokens["user"]["demo_live"] is True

    prompts = {
        row["name"]: row["id"]
        for row in (await client.get(f"{base}/prompts", headers=headers)).json()["prompts"]
    }
    outputs = {
        row["name"]: row["id"]
        for row in (await client.get(f"{base}/structured-outputs", headers=headers)).json()[
            "structured_outputs"
        ]
    }
    skills = {
        row["name"]: row["id"]
        for row in (await client.get(f"{base}/skills", headers=headers)).json()["skills"]
    }
    tools = {
        row["name"]: row["id"]
        for row in (await client.get(f"{base}/tools", headers=headers)).json()["tools"]
    }
    providers = (await client.get(f"{base}/llm-providers", headers=headers)).json()["providers"]
    model_rows = {
        row["model_id"]: row for provider in providers for row in provider["models"]
    }
    agents = {
        row["name"]: row["id"]
        for row in (await client.get(f"{base}/agents", headers=headers)).json()["agents"]
    }
    details = {
        name: (await client.get(f"{base}/agents/{agent_id}", headers=headers)).json()
        for name, agent_id in agents.items()
    }

    research = details["Research Brief"]
    assert research["llm_profile_id"] == model_rows["google/gemma-4-31b-it:free"]["id"]
    assert research["source_prompt_id"] == prompts["Research Brief"]
    assert research["structured_output_id"] == outputs["ResearchBrief"]
    assert research["skill_ids"] == [skills["Evidence_Check"]]
    assert research["subagent_ids"] == [agents["Document Analyst"]]
    assert research["params"]["max_tokens"] == 4096

    analyst = details["Document Analyst"]
    assert analyst["llm_profile_id"] == model_rows["particle-ai/particle-1:free"]["id"]
    assert analyst["source_prompt_id"] == prompts["Document Analyst"]
    assert analyst["structured_output_id"] == outputs["DocumentReview"]
    assert analyst["skill_ids"] == [skills["Review_Workbook"]]
    assert analyst["tool_ids"] == [tools["Percentage_Change"]]
    assert analyst["subagent_ids"] == []
    assert len(analyst["documents"]) == 6

    quick = details["Quick Answers"]
    assert quick["llm_profile_id"] == model_rows["am/nemotron-3-ultra-550b-a55b"]["id"]
    assert quick["structured_output_id"] is None
    assert quick["skill_ids"] == [] and quick["tool_ids"] == [] and quick["subagent_ids"] == []
    assert quick["files"] is None
    assert quick["params"] == {"streaming": True, "max_tokens": 1024, "reasoning": "off"}

    gemma = model_rows["google/gemma-4-31b-it:free"]
    assert gemma["context_window"] == 300_000
    assert gemma["input_price_per_million"] == 1.5
    assert gemma["output_price_per_million"] == 2.5
    assert "prices" not in gemma["sources"]


async def test_live_demo_rejected_requests_are_free_and_accepted_chat_reserves_once(
    client, db_session, monkeypatch, tmp_path
):
    from app.routers import playground

    _configure_live(monkeypatch, tmp_path)
    tokens, headers, user, base = await _enter(client)
    await _set_demo_runs(db_session, tokens["user"]["id"], 19)

    missing = await client.post(
        f"{base}/playground/sessions/missing/chat", headers=headers, json={"content": "Hi"}
    )
    assert missing.status_code == 404
    assert await _demo_runs(db_session, tokens["user"]["id"]) == 19

    session = await client.post(
        f"{base}/playground/sessions", headers=headers, json={"agent_id": (await _agent_id(client, base, headers))}
    )
    assert session.status_code == 201
    session_id = session.json()["id"]
    invalid_attachment = await client.post(
        f"{base}/playground/sessions/{session_id}/chat",
        headers=headers,
        json={"content": "Hi", "attachment_ids": ["missing"]},
    )
    assert invalid_attachment.status_code == 400
    assert await _demo_runs(db_session, tokens["user"]["id"]) == 19

    ineligible = await client.post(
        f"{base}/playground/messages/missing/openui-repair",
        headers=headers,
        json={"issues": ["bad"]},
    )
    assert ineligible.status_code == 404
    assert await _demo_runs(db_session, tokens["user"]["id"]) == 19

    async def empty_stream(*args, **kwargs):
        if False:
            yield {}

    monkeypatch.setattr(playground, "stream_turn", lambda *a, **k: empty_stream())
    accepted = await client.post(
        f"{base}/playground/sessions/{session_id}/chat", headers=headers, json={"content": "Hi"}
    )
    assert accepted.status_code == 200
    assert await _demo_runs(db_session, tokens["user"]["id"]) == 20
    refused = await client.post(
        f"{base}/playground/sessions/{session_id}/chat", headers=headers, json={"content": "Again"}
    )
    assert refused.status_code == 429


async def test_live_demo_chat_and_repair_race_reserves_exactly_one(
    client, db_session, monkeypatch, tmp_path
):
    from app.routers import playground
    from app.services import openui_repair

    _configure_live(monkeypatch, tmp_path)
    tokens, headers, user, base = await _enter(client)
    await _set_demo_runs(db_session, tokens["user"]["id"], 19)
    agent_id = await _agent_id(client, base, headers)
    session_response = await client.post(
        f"{base}/playground/sessions", headers=headers, json={"agent_id": agent_id}
    )
    assert session_response.status_code == 201
    session_id = session_response.json()["id"]

    workspace_id = base.rsplit("/", 1)[-1]
    chat_session = ChatSession(
        workspace_id=workspace_id, agent_id=agent_id, title="Recorded", created_by=user["id"]
    )
    db_session.add(chat_session)
    await db_session.flush()
    message = ChatMessage(
        session_id=chat_session.id,
        role="assistant",
        content="root = Stack([])",
        output_format="openui",
        status="completed",
    )
    db_session.add(message)
    await db_session.commit()
    message_id = message.id

    async def empty_stream(*args, **kwargs):
        if False:
            yield {}

    class FakeModel:
        async def ainvoke(self, *args, **kwargs):
            return SimpleNamespace(content="root = Stack([])", usage_metadata=None)

    monkeypatch.setattr(playground, "stream_turn", lambda *a, **k: empty_stream())
    monkeypatch.setattr(openui_repair, "build_chat_model", lambda *a, **k: FakeModel())

    chat_reply, repair_reply = await asyncio.gather(
        client.post(
            f"{base}/playground/sessions/{session_id}/chat",
            headers=headers,
            json={"content": "Hi"},
        ),
        client.post(
            f"{base}/playground/messages/{message_id}/openui-repair",
            headers=headers,
            json={"issues": ["bad"]},
        ),
    )
    statuses = sorted([chat_reply.status_code, repair_reply.status_code])
    assert statuses == [200, 429], (chat_reply.text, repair_reply.text)
    assert await _demo_runs(db_session, tokens["user"]["id"]) == 20
    executions = (
        await db_session.execute(
            select(Execution).where(
                Execution.workspace_id == workspace_id,
                Execution.trigger_type.in_(("chat", "openui_repair")),
            )
        )
    ).scalars().all()
    assert len(executions) == 1


async def test_live_demo_failed_execution_insert_rolls_back_reservation(
    client, db_session, monkeypatch, tmp_path
):
    from app.routers import playground

    _configure_live(monkeypatch, tmp_path)
    tokens, headers, user, base = await _enter(client)
    await _set_demo_runs(db_session, tokens["user"]["id"], 19)
    agent_id = await _agent_id(client, base, headers)
    session_response = await client.post(
        f"{base}/playground/sessions", headers=headers, json={"agent_id": agent_id}
    )
    assert session_response.status_code == 201
    session_id = session_response.json()["id"]

    def fail_execution(*args, **kwargs):
        raise RuntimeError("execution insert failed")

    monkeypatch.setattr(playground, "Execution", fail_execution)
    with pytest.raises(RuntimeError):
        await client.post(
            f"{base}/playground/sessions/{session_id}/chat",
            headers=headers,
            json={"content": "Hi"},
        )
    assert await _demo_runs(db_session, tokens["user"]["id"]) == 19
    executions = await db_session.scalar(select(func.count()).select_from(Execution))
    assert executions == 0


async def test_live_demo_limits_use_total_and_addition_rules(client, monkeypatch, tmp_path):
    _configure_live(monkeypatch, tmp_path)
    tokens, headers, user, base = await _enter(client)

    for number in range(8):
        reply = await client.post(
            f"{base}/prompts",
            headers=headers,
            json={"name": f"Visitor prompt {number}", "content": "x"},
        )
        assert reply.status_code == 200, reply.text
    ninth = await client.post(
        f"{base}/prompts", headers=headers, json={"name": "Ninth", "content": "x"}
    )
    assert ninth.status_code == 409

    for number in range(10):
        reply = await client.post(
            f"{base}/skills",
            headers=headers,
            json={"name": f"VisitorSkill{number}", "description": "x", "content": "x"},
        )
        assert reply.status_code == 200, reply.text
    eleventh = await client.post(
        f"{base}/skills",
        headers=headers,
        json={"name": "VisitorSkill10", "description": "x", "content": "x"},
    )
    assert eleventh.status_code == 409


class _FlakyStorage:
    def __init__(self, inner, fail_on):
        self._inner = inner
        self.fail_on = fail_on
        self.calls = 0

    async def upload_file(self, key, data, *, content_type):
        self.calls += 1
        if self.calls == self.fail_on:
            raise StorageError("upload failed")
        await self._inner.upload_file(key, data, content_type=content_type)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _FailCommitSession:
    def __init__(self, session, after=False):
        self._session = session
        self.after = after

    def __getattr__(self, name):
        return getattr(self._session, name)

    async def commit(self):
        if self.after:
            await self._session.commit()
        raise RuntimeError("commit acknowledgement lost")


async def _configure_recorded_rollback(monkeypatch, tmp_path, session_factory):
    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_ENABLED", True)
    monkeypatch.setattr(settings, "SANDBOX_BACKEND", "docker")
    monkeypatch.setattr(settings, "DEMO_MODELS", SecretStr(""))
    monkeypatch.setattr(settings, "DEMO_EXTRA_MODEL", SecretStr(""))
    monkeypatch.setattr(settings, "LLM_ENCRYPTION_KEY", "")
    base_storage = FilesystemStorage(tmp_path)
    monkeypatch.setattr(demo_workspace, "get_storage", lambda: base_storage)
    monkeypatch.setattr(demo_workspace, "async_session", session_factory)
    return base_storage


async def _set_demo_runs(db_session, user_id, value):
    await db_session.execute(update(User).where(User.id == user_id).values(demo_runs=value))
    await db_session.commit()


async def _demo_runs(db_session, user_id):
    return await db_session.scalar(select(User.demo_runs).where(User.id == user_id))


async def _agent_id(client, base, headers):
    agents = (await client.get(f"{base}/agents", headers=headers)).json()["agents"]
    return agents[0]["id"]


async def _count(session_factory, model, *where):
    async with session_factory() as session:
        statement = select(func.count()).select_from(model)
        if where:
            statement = statement.where(*where)
        return await session.scalar(statement)


async def test_demo_entry_session_failure_before_upload_leaves_nothing(
    monkeypatch, tmp_path, session_factory, db_session
):
    await _configure_recorded_rollback(monkeypatch, tmp_path, session_factory)

    async def fail_session(db, **kwargs):
        raise RuntimeError("session failed")

    monkeypatch.setattr(demo_workspace, "add_session", fail_session)
    with pytest.raises(RuntimeError):
        await demo_workspace.provision_demo(
            db_session, "203.0.113.1", refresh_token=new_refresh_token()
        )
    assert await _count(session_factory, User) == 0
    assert await _count(session_factory, Workspace) == 0
    assert await _count(session_factory, StoragePurge) == 0
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


async def test_demo_entry_partial_upload_failure_queues_all_attempted_keys(
    monkeypatch, tmp_path, session_factory, db_session
):
    base_storage = await _configure_recorded_rollback(monkeypatch, tmp_path, session_factory)
    flaky = _FlakyStorage(base_storage, fail_on=2)
    monkeypatch.setattr(demo_workspace, "get_storage", lambda: flaky)
    with pytest.raises(StorageError):
        await demo_workspace.provision_demo(
            db_session, "203.0.113.1", refresh_token=new_refresh_token()
        )
    assert await _count(session_factory, User) == 0
    assert await _count(session_factory, Workspace) == 0
    assert await _count(session_factory, StoragePurge) == 6
    from app.services.file_sweeper import run_sweep

    async with session_factory() as check:
        await run_sweep(check, base_storage, datetime.now(timezone.utc), 50)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


async def test_demo_entry_commit_failure_verifies_and_purges(
    monkeypatch, tmp_path, session_factory, db_session
):
    await _configure_recorded_rollback(monkeypatch, tmp_path, session_factory)
    wrapper = _FailCommitSession(db_session)
    with pytest.raises(RuntimeError):
        await demo_workspace.provision_demo(
            wrapper, "203.0.113.1", refresh_token=new_refresh_token()
        )
    assert await _count(session_factory, User) == 0
    assert await _count(session_factory, StoragePurge) == 6


async def test_demo_entry_lost_commit_ack_keeps_committed_files(
    monkeypatch, tmp_path, session_factory, db_session
):
    await _configure_recorded_rollback(monkeypatch, tmp_path, session_factory)
    wrapper = _FailCommitSession(db_session, after=True)
    with pytest.raises(RuntimeError):
        await demo_workspace.provision_demo(
            wrapper, "203.0.113.1", refresh_token=new_refresh_token()
        )
    assert await _count(session_factory, User) == 1
    assert await _count(session_factory, StoragePurge) == 0
    assert len([p for p in tmp_path.rglob("*") if p.is_file()]) == 6


async def test_demo_entry_response_failure_after_commit_preserves_files(
    client, monkeypatch, tmp_path, session_factory
):
    await _configure_recorded_rollback(monkeypatch, tmp_path, session_factory)
    from app.routers import auth as auth_router

    def fail_response(*args, **kwargs):
        raise RuntimeError("response failed")

    monkeypatch.setattr(auth_router.UserResponse, "model_validate", fail_response)
    with pytest.raises(RuntimeError):
        await client.post("/api/auth/demo")
    assert await _count(session_factory, User) == 1
    assert await _count(session_factory, StoragePurge) == 0
    assert len([p for p in tmp_path.rglob("*") if p.is_file()]) == 6


async def test_demo_entry_works_without_model_credentials_and_samples_are_read_before_lock(
    monkeypatch, tmp_path, session_factory, db_session
):
    await _configure_recorded_rollback(monkeypatch, tmp_path, session_factory)
    order = []
    original_read = demo_workspace.read_sample_files

    def tracked_read():
        order.append("read")
        return original_read()

    original_execute = db_session.execute

    async def tracked_execute(*args, **kwargs):
        if "mokinjay.demo.admission" in str(args[0] if args else ""):
            order.append("lock")
        return await original_execute(*args, **kwargs)

    monkeypatch.setattr(demo_workspace, "read_sample_files", tracked_read)
    monkeypatch.setattr(db_session, "execute", tracked_execute)
    user, session = await demo_workspace.provision_demo(
        db_session, "203.0.113.1", refresh_token=new_refresh_token()
    )
    assert order == ["read", "lock"]
    assert user.demo_expires_at is not None and session.user_id == user.id
