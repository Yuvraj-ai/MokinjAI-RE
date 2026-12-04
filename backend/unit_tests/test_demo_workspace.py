from datetime import datetime, timedelta, timezone
import json
from unittest.mock import AsyncMock, Mock

from cryptography.fernet import Fernet
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.config import get_settings
from app.models.connector import ConnectorInstance
from app.models.session import Session
from app.models.storage_purge import StoragePurge
from app.models.user import User
from app.models.workspace import Workspace
from app.services import demo_workspace
from app.services.demo_workspace import reap_expired_demos
from app.services.model_catalog import CatalogEntry


async def test_public_demo_is_disabled_by_default(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "DEMO_ENABLED", False)
    assert (await client.post("/api/auth/demo")).status_code == 503


@pytest.mark.parametrize(
    ("sandbox", "value", "reason"),
    [
        ("auto", "", "SANDBOX_BACKEND must be docker or instabox"),
        ("docker", "", "DEMO_MODELS is empty"),
        ("docker", '["secret-value",', "DEMO_MODELS is not valid JSON"),
        ("docker", '"[]"', "DEMO_MODELS must be a JSON array with exactly two entries"),
        ("docker", '[{"name":"x","provider":"secret-value","model_id":"x","api_key":"secret-value"},{}]',
         "DEMO_MODELS entry 1 has an invalid provider"),
    ],
)
async def test_demo_configuration_errors_are_logged_without_values(client, monkeypatch, sandbox, value, reason):
    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_ENABLED", True)
    monkeypatch.setattr(settings, "SANDBOX_BACKEND", sandbox)
    monkeypatch.setattr(settings, "DEMO_MODELS", SecretStr(value))
    warning = Mock()
    monkeypatch.setattr(demo_workspace.logger, "warning", warning)

    response = await client.post("/api/auth/demo")

    assert response.status_code == 503
    assert response.json() == {"detail": "The public demo is currently unavailable."}
    warning.assert_any_call("Demo entry blocked: %s", reason)
    assert "secret-value" not in str(warning.call_args_list)


@pytest.mark.parametrize("extra", [False, True])
async def test_demo_isolation_limits_and_cleanup(client, db_session, monkeypatch, tmp_path, extra):
    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_ENABLED", True)
    monkeypatch.setattr(settings, "SANDBOX_BACKEND", "docker")
    monkeypatch.setattr(settings, "DEMO_MODELS", SecretStr(json.dumps([
        {"name": "Demo Gemma", "provider": "openrouter", "model_id": "google/gemma-4-31b-it:free", "api_key": "test-model-a"},
        {"name": "Demo Particle", "provider": "openrouter", "model_id": "particle-ai/particle-1:free", "api_key": "test-model-b"},
    ])))
    custom_model = {
        "name": "Nemotron 3 Ultra",
        "provider": "custom",
        "model_id": "am/nemotron-3-ultra-550b-a55b",
        "base_url": "https://anymodel.org/v1/",
        "api_key": "test-extra-model",
        "context_window": 1_000_000,
    }
    monkeypatch.setattr(settings, "DEMO_EXTRA_MODEL", SecretStr(json.dumps(custom_model) if extra else ""))
    metadata = {
        "google/gemma-4-31b-it:free": (262_144, 32_768),
        "particle-ai/particle-1:free": (1_048_576, 943_718),
    }
    catalog = {
        model_id: CatalogEntry(None, window, output, 0, 0, None, True, image_input=True, reasoning=True)
        for model_id, (window, output) in metadata.items()
    }
    monkeypatch.setattr(demo_workspace, "load_openrouter", AsyncMock(return_value=catalog))
    monkeypatch.setattr(settings, "LLM_ENCRYPTION_KEY", Fernet.generate_key().decode())
    from app.services.storage.filesystem import FilesystemStorage
    from app.routers import files
    storage = FilesystemStorage(tmp_path)
    monkeypatch.setattr(demo_workspace, "get_storage", lambda: storage)
    monkeypatch.setattr(files, "get_storage", lambda: storage)

    async def enter():
        response = await client.post("/api/auth/demo")
        assert response.status_code == 200, response.text
        tokens = response.json()
        headers = {"Authorization": f"Bearer {tokens['access_token']}"}
        user = (await client.get("/api/auth/me", headers=headers)).json()
        assert user["demo_expires_at"]
        assert user == tokens["user"]
        workspaces = (await client.get("/api/workspaces", headers=headers)).json()
        assert len(workspaces) == 1
        return tokens, headers, user, f"/api/workspaces/{workspaces[0]['id']}"

    tokens, headers, user, base = await enter()
    _, other_headers, _, other_base = await enter()
    assert base != other_base
    assert (await client.get(f"{base}/agents", headers=other_headers)).status_code == 404

    async def get(path):
        response = await client.get(f"{base}{path}", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    agents = (await get("/agents"))["agents"]
    assert len(agents) == (3 if extra else 2)
    agent_id = agents[0]["id"]
    quick_answers = None
    for agent in agents:
        detail = await get(f"/agents/{agent['id']}")
        assert detail["status"] == "ready"
        assert "openui" in detail["capabilities"]["output_formats"]
        if agent["name"] == "Quick Answers":
            quick_answers = detail
            assert detail["params"] == {"streaming": True, "max_tokens": 1024, "reasoning": "off"}
            assert detail["structured_output_id"] is None
            assert detail["files"] is None
            assert detail["tool_ids"] == []
        else:
            assert detail["params"]["max_tokens"] == 4096
    providers = (await get("/llm-providers"))["providers"]
    assert len(providers) == (3 if extra else 2)
    model_rows = [row for provider in providers if provider["provider"] == "openrouter" for row in provider["models"]]
    assert {row["model_id"]: (row["context_window"], row["max_output_tokens"]) for row in model_rows} == metadata
    for row in model_rows:
        assert row["input_modalities"] == ["text", "image"]
        assert row["sources"]["limits"] == "openrouter"
    if extra:
        custom = next(provider for provider in providers if provider["provider"] == "custom")
        assert custom["base_url"] == custom_model["base_url"]
        assert custom["models"][0]["model_id"] == custom_model["model_id"]
        assert custom["models"][0]["context_window"] == 1_000_000
        assert quick_answers["llm_profile_id"] == custom["models"][0]["id"]
        assert (await client.delete(f"{base}/llm-providers/{custom['id']}", headers=headers)).status_code == 403
    else:
        assert quick_answers is None
    assert (await client.delete(f"{base}/agents/{agent_id}", headers=headers)).status_code == 403
    edited = await client.patch(f"{base}/agents/{agent_id}/prompt", headers=headers, json={"system_prompt": "New demo prompt"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["name"] == agents[0]["name"]

    for path, name in [
        ("/prompts", "prompts"), ("/structured-outputs", "structured_outputs"),
        ("/skills", "skills"), ("/tools", "tools"), ("/llm-providers", "providers"),
    ]:
        examples = (await get(path))[name]
        assert len(examples) >= 1
        assert (await client.delete(f"{base}{path}/{examples[0]['id']}", headers=headers)).status_code == 403

    docs = (await get("/files/documents"))["documents"]
    assert sorted(doc["filename"].rsplit(".", 1)[1] for doc in docs) == ["docx", "docx", "pdf", "pdf", "xlsx", "xlsx"]
    assert (await client.get(f"{base}/files/documents/{docs[0]['id']}/download", headers=headers)).status_code == 200
    assert (await client.get("/api/cloud-connections/onedrive/authorize", headers=headers)).status_code == 403
    assert (await client.post(f"{base}/files/documents", headers=headers, files={"file": ("sample.pdf", b"%PDF")})).status_code == 403
    assert (await get("/api-keys"))[0]["status"] == "disabled"
    assert (await get("/connectors"))["total"] == 0
    unsafe_connector = await client.post(f"{base}/connectors", headers=headers, json={
        "name": "Host filesystem", "connector_type": "filesystem", "config": {"path": "/"},
    })
    assert unsafe_connector.status_code == 403
    connector = await client.post(f"{base}/connectors", headers=headers, json={
        "name": "Temporary MCP", "connector_type": "custom_mcp", "trust_server": True,
        "config": {"url": "https://example.com/mcp", "use_in_chats": True, "auth_type": "api_key"},
        "auth_secret": "fake-connector-key",
    })
    assert connector.status_code == 201, connector.text
    connection = await client.post(f"{base}/external-databases", headers=headers, json={
        "name": "Demo database", "kind": "postgres", "database_name": "example", "uri": "postgresql://guest@db.example.com/example",
    })
    assert connection.status_code == 201, connection.text
    assert (await client.get(f"{base}/external-databases/{connection.json()['id']}/schema", headers=headers)).status_code == 403

    for number in range(9):
        response = await client.post(f"{base}/prompts", headers=headers, json={
            "name": f"Visitor prompt {number}", "content": f"Instructions {number}",
        })
        assert response.status_code == (200 if number < 8 else 409), response.text
    session_ids = []
    for _ in range(11):
        response = await client.post(f"{base}/playground/sessions", headers=headers, json={"agent_id": agent_id})
        assert response.status_code == 201, response.text
        session_ids.append(response.json()["id"])
    assert (await get("/playground/sessions"))["total"] == 10
    assert (await client.get(f"{base}/playground/sessions/{session_ids[0]}", headers=headers)).status_code == 404

    # Do not call an external model. An exhausted demo must be rejected before a chat is admitted.
    await db_session.execute(update(User).where(User.id == user["id"]).values(demo_runs=20))
    await db_session.commit()
    response = await client.post(f"{base}/playground/sessions/{session_ids[-1]}/chat", headers=headers, json={"content": "Hi"})
    assert response.status_code == 429, response.text

    # The refresh token cannot renew a demo, and cleanup removes its credentials and files.
    refresh = await client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refresh.status_code == 200
    assert (await get("/agents"))["total"] == (3 if extra else 2)
    expiry = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db_session.execute(update(User).where(User.id == user["id"]).values(demo_expires_at=expiry))
    await db_session.execute(update(Session).where(Session.user_id == user["id"]).values(expires_at=expiry))
    await db_session.commit()
    assert (await client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})).status_code == 401
    await reap_expired_demos(db_session)
    assert await db_session.scalar(select(func.count()).select_from(Workspace)) == 1
    assert await db_session.scalar(select(func.count()).select_from(ConnectorInstance)) == 0
    assert await db_session.scalar(select(func.count()).select_from(StoragePurge)) == 6
