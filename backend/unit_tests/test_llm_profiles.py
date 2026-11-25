"""The one-model LLM profile endpoints.

Writes moved to /llm-providers: the old test-and-save endpoints answer 410.
Listing and delete stay, and listing now names each model's connection.
"""

import httpx
import pytest

from app.services.llm_probe import LlmProbeError, probe_llm
from unit_tests.factories import build_model, make_model


def _body(**overrides):
    payload = {
        "name": "Workhorse",
        "provider": "openai",
        "model_id": "gpt-4o",
        "api_key": "sk-plain-key",
        "input_price_per_million": 2.5,
        "output_price_per_million": 10.0,
        "cache_price_per_million": 1.25,
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_legacy_test_endpoints_are_gone(client, auth_headers, test_workspace, db_session):
    profile = await make_model(db_session, test_workspace.id)
    await db_session.commit()
    base = f"/api/workspaces/{test_workspace.id}/llm-profiles"

    created = await client.post(f"{base}/test", json=_body(), headers=auth_headers)
    retested = await client.post(f"{base}/{profile.id}/test", json=_body(), headers=auth_headers)

    assert created.status_code == 410
    assert created.json()["detail"] == "Use /llm-providers"
    assert retested.status_code == 410
    assert retested.json()["detail"] == "Use /llm-providers"


@pytest.mark.asyncio
async def test_list_names_the_connection_of_each_model(client, auth_headers, test_workspace, db_session):
    profile = await make_model(
        db_session, test_workspace.id, connection_name="Team OpenAI", base_url="https://llm.example/v1"
    )
    await db_session.commit()

    response = await client.get(
        f"/api/workspaces/{test_workspace.id}/llm-profiles", headers=auth_headers
    )

    assert response.status_code == 200
    row = response.json()["profiles"][0]
    assert row["id"] == profile.id
    assert row["connection_id"] == profile.provider_connection_id
    assert row["connection_name"] == "Team OpenAI"
    assert row["base_url"] == "https://llm.example/v1"


@pytest.mark.asyncio
async def test_probe_llm_timeout_raises_llm_probe_error(monkeypatch):
    async def fake_send(*args, **kwargs):
        raise httpx.ReadTimeout("Request timed out")

    monkeypatch.setattr("app.services.llm_probe._send", fake_send)

    with pytest.raises(LlmProbeError) as exc_info:
        await probe_llm(
            provider="openai",
            model_id="gpt-4o",
            api_key="test-key",
            base_url=None,
        )

    assert "Request timed out after 120s" in str(exc_info.value)


@pytest.mark.asyncio
async def test_probe_llm_connect_error_raises_llm_probe_error(monkeypatch):
    async def fake_send(*args, **kwargs):
        raise httpx.ConnectError("Connection refused")

    monkeypatch.setattr("app.services.llm_probe._send", fake_send)

    with pytest.raises(LlmProbeError) as exc_info:
        await probe_llm(
            provider="openai",
            model_id="gpt-4o",
            api_key="test-key",
            base_url=None,
        )

    assert "Connection failed: Connection refused" in str(exc_info.value)


@pytest.mark.asyncio
async def test_delete_is_refused_while_an_agent_uses_the_profile(
    client, auth_headers, test_workspace, db_session
):
    from app.models.agent import Agent
    from app.models.llm_profile import LlmProfile

    profile = build_model(test_workspace.id, name="In use", model_id="gpt-4o")
    db_session.add(profile)
    await db_session.commit()
    db_session.add(
        Agent(
            workspace_id=test_workspace.id,
            name="Uses it",
            llm_profile_id=profile.id,
            system_prompt="Hi",
        )
    )
    await db_session.commit()

    response = await client.delete(
        f"/api/workspaces/{test_workspace.id}/llm-profiles/{profile.id}",
        headers=auth_headers,
    )
    assert response.status_code == 409
    assert "Uses it" in response.json()["detail"]

