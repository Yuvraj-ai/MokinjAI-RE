"""Recorded public demo: no credentials, read-only browse, seeded recorded runs."""

from unittest.mock import AsyncMock

from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select, update

from app.config import get_settings
from app.models.llm_provider import LlmProviderConnection
from app.models.user import User
from app.services import demo_workspace


def _configure_recorded(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_ENABLED", True)
    monkeypatch.setattr(settings, "SANDBOX_BACKEND", "docker")
    monkeypatch.setattr(settings, "DEMO_MODELS", SecretStr(""))
    monkeypatch.setattr(settings, "DEMO_EXTRA_MODEL", SecretStr(""))
    monkeypatch.setattr(settings, "LLM_ENCRYPTION_KEY", "")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")

    from app.routers import files
    from app.services.storage.filesystem import FilesystemStorage

    storage = FilesystemStorage(tmp_path)
    monkeypatch.setattr(demo_workspace, "get_storage", lambda: storage)
    monkeypatch.setattr(files, "get_storage", lambda: storage)
    monkeypatch.setattr(
        demo_workspace,
        "load_openrouter",
        AsyncMock(side_effect=AssertionError("recorded demo must not fetch the catalogue")),
    )
    return storage


async def test_recorded_demo_works_without_credentials_and_blocks_writes(
    client, db_session, monkeypatch, tmp_path
):
    _configure_recorded(monkeypatch, tmp_path)

    response = await client.post("/api/auth/demo")
    assert response.status_code == 200, response.text
    tokens = response.json()
    assert tokens["user"]["demo_live"] is False
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    workspaces = (await client.get("/api/workspaces", headers=headers)).json()
    assert len(workspaces) == 1
    base = f"/api/workspaces/{workspaces[0]['id']}"

    agents = (await client.get(f"{base}/agents", headers=headers)).json()["agents"]
    assert {agent["name"] for agent in agents} == {"Research Brief", "Document Analyst"}
    for agent in agents:
        detail = (await client.get(f"{base}/agents/{agent['id']}", headers=headers)).json()
        assert detail["status"] == "ready"
        assert "openui" in detail["capabilities"]["output_formats"]

    providers = (await client.get(f"{base}/llm-providers", headers=headers)).json()["providers"]
    assert len(providers) == 2
    assert all(provider["status"] == "recorded" for provider in providers)
    assert all(provider["has_api_key"] is False for provider in providers)
    assert all(model["status"] == "recorded" for provider in providers for model in provider["models"])
    connections = (await db_session.execute(select(LlmProviderConnection))).scalars().all()
    assert connections and all(row.encrypted_api_key == b"" for row in connections)

    documents = (await client.get(f"{base}/files/documents", headers=headers)).json()["documents"]
    assert len(documents) == 6
    assert (
        await client.get(f"{base}/files/documents/{documents[0]['id']}/download", headers=headers)
    ).status_code == 200

    sessions = (await client.get(f"{base}/playground/sessions", headers=headers)).json()
    assert sessions["total"] == 2
    titles = {session["title"] for session in sessions["sessions"]}
    assert titles == {
        "Compare April and May sales",
        "Summarize the operations notes",
    }
    details = [
        (await client.get(f"{base}/playground/sessions/{session['id']}", headers=headers)).json()
        for session in sessions["sessions"]
    ]
    for detail in details:
        roles = [message["role"] for message in detail["messages"]]
        assert roles == ["user", "assistant"]
        assistant = detail["messages"][1]
        assert assistant["status"] == "completed"
        assert assistant["content"]
        assert assistant["execution_id"]
        types = [event["type"] for event in assistant["activity"]]
        assert "files_staged" in types
        assert any(
            event.get("kind") == "subagent" or event.get("name") in {"read_file", "inspect_file"}
            for event in assistant["activity"]
        )
        assert "answer_confirmed" in types

    logs = (await client.get(f"{base}/activity/logs", headers=headers)).json()
    assert logs["total"] == 2
    assert all(row["status"] == "completed" and row["recorded"] is True for row in logs["rows"])
    detail = await client.get(f"{base}/activity/logs/{logs['rows'][0]['id']}", headers=headers)
    assert detail.status_code == 200

    await db_session.execute(update(User).where(User.id == tokens["user"]["id"]).values(demo_runs=19))
    await db_session.commit()
    session_id = sessions["sessions"][0]["id"]
    message_id = next(
        message["id"]
        for item in details
        for message in item["messages"]
        if message["role"] == "assistant"
    )
    starter_agent = agents[0]["id"]
    prompt = (await client.get(f"{base}/prompts", headers=headers)).json()["prompts"][0]
    for method, path, body in [
        ("POST", f"{base}/playground/sessions/{session_id}/chat", {"content": "Hi"}),
        ("POST", f"{base}/playground/messages/{message_id}/openui-repair", {"issues": ["bad"]}),
        ("PATCH", f"{base}/agents/{starter_agent}/prompt", {"system_prompt": "Hijacked"}),
        ("POST", f"{base}/prompts", {"name": "Mine", "content": "x"}),
        ("DELETE", f"{base}/agents/{starter_agent}", None),
        ("DELETE", f"{base}/prompts/{prompt['id']}", None),
        ("POST", f"{base}/connectors", {"name": "x", "connector_type": "custom_mcp"}),
        ("POST", f"{base}/external-databases", {"name": "x"}),
        ("GET", f"{base}/external-databases/missing/schema", None),
        ("POST", f"{base}/llm-providers/test", {"name": "x", "provider": "openai", "api_key": "k"}),
        ("POST", f"{base}/connectors/oauth/callback", {"code": "x"}),
        ("GET", "/api/cloud-connections/onedrive/authorize", None),
    ]:
        reply = await client.request(method, path, headers=headers, json=body)
        assert reply.status_code == 403, (method, path, reply.status_code, reply.text)

    counts = (await client.get(f"{base}/activity/logs", headers=headers)).json()
    assert counts["total"] == 2
    user_row = await db_session.get(User, tokens["user"]["id"])
    assert user_row.demo_runs == 19

    _, other_headers, _, other_base = await _enter(client)
    assert (await client.get(f"{base}/agents", headers=other_headers)).status_code == 404
    assert other_base != base


async def _enter(client):
    response = await client.post("/api/auth/demo")
    assert response.status_code == 200, response.text
    tokens = response.json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    workspaces = (await client.get("/api/workspaces", headers=headers)).json()
    return tokens, headers, tokens["user"], f"/api/workspaces/{workspaces[0]['id']}"


def test_demo_operation_allowlists_match_registered_routes():
    from app.main import app
    from app.middleware.demo import LIVE_WRITE_OPERATIONS, RECORDED_OPERATIONS

    spec = app.openapi()
    registered = {
        (method.upper(), path) for path, methods in spec["paths"].items() for method in methods
    }
    assert RECORDED_OPERATIONS <= registered
    assert LIVE_WRITE_OPERATIONS <= registered
    assert not (RECORDED_OPERATIONS & LIVE_WRITE_OPERATIONS)
    # Starting/callback OAuth and database schema probing are never approved.
    for method, path in LIVE_WRITE_OPERATIONS:
        assert not path.endswith("/oauth/start") and not path.endswith("/oauth/callback")
    assert ("GET", "/api/workspaces/{workspace_id}/external-databases/{connection_id}/schema") not in RECORDED_OPERATIONS


async def test_recorded_demo_does_not_need_an_encryption_key_or_catalog(
    client, monkeypatch, tmp_path
):
    settings = get_settings()
    _configure_recorded(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "LLM_ENCRYPTION_KEY", Fernet.generate_key().decode())
    # The catalogue already raises if touched; entry still succeeds.
    assert (await client.post("/api/auth/demo")).status_code == 200


async def test_recorded_demo_cleanup_removes_workspace_files_and_runs(
    client, db_session, monkeypatch, tmp_path
):
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import func

    from app.models.chat import ChatSession
    from app.models.execution import Execution
    from app.models.session import Session
    from app.models.workspace import Workspace
    from app.services.demo_workspace import reap_expired_demos

    storage = _configure_recorded(monkeypatch, tmp_path)
    _tokens, _headers, user, _base = await _enter(client)
    expiry = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db_session.execute(
        update(User).where(User.id == user["id"]).values(demo_expires_at=expiry)
    )
    await db_session.execute(
        update(Session).where(Session.user_id == user["id"]).values(expires_at=expiry)
    )
    await db_session.commit()
    await reap_expired_demos(db_session)
    from app.models.storage_purge import StoragePurge
    from app.services.file_sweeper import run_sweep

    for model in (User, Workspace, Execution, ChatSession):
        assert await db_session.scalar(select(func.count()).select_from(model)) == 0
    assert await db_session.scalar(select(func.count()).select_from(StoragePurge)) == 6
    await run_sweep(db_session, storage, datetime.now(timezone.utc), 50)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []
