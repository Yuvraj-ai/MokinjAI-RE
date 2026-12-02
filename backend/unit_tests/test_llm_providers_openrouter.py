"""OpenRouter connections: key check, models added by ID from the catalogue, Sync."""

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.config import get_settings
from app.models.agent import Agent
from app.models.llm_profile import LlmProfile
from app.services.llm_probe import ConnectionCheck, check_connection
from app.services.model_catalog import CatalogEntry
from app.services.reasoning_levels import OPENROUTER_LEVELS


@pytest.fixture
def encryption_key():
    settings = get_settings()
    previous = getattr(settings, "LLM_ENCRYPTION_KEY", "")
    settings.LLM_ENCRYPTION_KEY = Fernet.generate_key().decode()
    yield settings.LLM_ENCRYPTION_KEY
    settings.LLM_ENCRYPTION_KEY = previous


def _entry(**kw):
    base = dict(
        name="DeepSeek V4 Flash", context_window=163840, max_output_tokens=65536,
        input_price=0.2, output_price=0.8, cache_read_price=0.02, text_output=True,
        image_input=False, reasoning=True,
    )
    base.update(kw)
    return CatalogEntry(**base)


CATALOG = {
    "deepseek/deepseek-v4-flash": _entry(),
    "acme/plain": _entry(name="Plain", reasoning=False, image_input=True),
}


def _patch(monkeypatch, check=ConnectionCheck("ok"), catalog=None):
    state = {"catalog": CATALOG if catalog is None else catalog}

    async def fake_check(**_):
        return check

    async def fake_catalog(**_):
        return state["catalog"]

    async def no_probe(**_):
        raise AssertionError("OpenRouter models are checked against the catalogue, not probed")

    monkeypatch.setattr("app.routers.llm_providers.check_connection", fake_check)
    monkeypatch.setattr("app.routers.llm_providers.load_openrouter", fake_catalog)
    monkeypatch.setattr("app.routers.llm_providers.probe_models", no_probe)
    return state


def _url(workspace, suffix=""):
    return f"/api/workspaces/{workspace.id}/llm-providers{suffix}"


def _model(model_id, **kw):
    payload = {
        "model_id": model_id, "name": model_id,
        "input_price_per_million": 0, "output_price_per_million": 0, "cache_price_per_million": 0,
    }
    payload.update(kw)
    return payload


def _body(models, **kw):
    payload = {"name": "OpenRouter", "provider": "openrouter", "api_key": "sk-or-key", "models": models}
    payload.update(kw)
    return payload


async def _save(client, headers, workspace, models):
    response = await client.post(_url(workspace, "/test"), json=_body(models), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["saved"] is True
    return response.json()["provider"]


@pytest.mark.asyncio
async def test_key_check_uses_the_openrouter_key_endpoint():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(401)

    result = await check_connection(
        provider="openrouter", api_key="sk-or", base_url=None, transport=httpx.MockTransport(handler)
    )
    assert seen == {"url": "https://openrouter.ai/api/v1/key", "auth": "Bearer sk-or"}
    assert (result.outcome, result.field) == ("failed", "api_key")


@pytest.mark.asyncio
async def test_openrouter_bad_key_saves_nothing(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, check=ConnectionCheck("failed", "api_key", "The API key was rejected (HTTP 401)"))
    response = await client.post(
        _url(test_workspace, "/test"), json=_body([_model("deepseek/deepseek-v4-flash")]), headers=auth_headers
    )
    body = response.json()
    assert body["saved"] is False
    assert body["connection"]["field"] == "api_key"
    assert (await db_session.execute(select(LlmProfile))).scalars().all() == []


@pytest.mark.asyncio
async def test_openrouter_unknown_model_id_is_refused_naming_it(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    response = await client.post(
        _url(test_workspace, "/test"), json=_body([_model("nobody/nothing")]), headers=auth_headers
    )
    assert response.status_code == 400
    assert "nobody/nothing" in response.text


@pytest.mark.asyncio
async def test_openrouter_rejects_base_url(client, auth_headers, test_workspace, encryption_key, monkeypatch):
    _patch(monkeypatch)
    response = await client.post(
        _url(test_workspace, "/test"),
        json=_body([_model("deepseek/deepseek-v4-flash")], base_url="https://elsewhere/v1"),
        headers=auth_headers,
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_openrouter_model_fills_limits_prices_inputs_and_levels_from_catalogue(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    provider = await _save(
        client, auth_headers, test_workspace,
        [_model("deepseek/deepseek-v4-flash"), _model("acme/plain")],
    )
    assert provider["base_url"] is None
    models = {m["model_id"]: m for m in provider["models"]}
    flash = models["deepseek/deepseek-v4-flash"]
    assert flash["status"] == "verified"
    assert flash["context_window"] == 163840
    assert flash["max_output_tokens"] == 65536
    assert flash["input_price_per_million"] == 0.2
    assert flash["output_price_per_million"] == 0.8
    assert flash["cache_price_per_million"] == 0.02
    assert flash["input_modalities"] == ["text"]
    assert flash["reasoning_levels"] == OPENROUTER_LEVELS
    assert flash["sources"] == {
        "limits": "openrouter", "prices": "openrouter", "inputs": "openrouter", "reasoning": "openrouter",
    }
    plain = models["acme/plain"]
    assert plain["input_modalities"] == ["text", "image"]
    assert plain["reasoning_levels"] is None
    assert "reasoning" not in plain["sources"]


@pytest.mark.asyncio
async def test_openrouter_user_values_win_and_carry_no_source(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    provider = await _save(
        client, auth_headers, test_workspace,
        [_model("deepseek/deepseek-v4-flash", context_window=50000, input_price_per_million=9)],
    )
    flash = provider["models"][0]
    assert flash["context_window"] == 50000
    assert flash["input_price_per_million"] == 9
    assert "limits" not in flash["sources"] and "prices" not in flash["sources"]


@pytest.mark.asyncio
async def test_openrouter_sync_refreshes_sourced_rows_retires_missing_ids_and_never_deletes(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = await _save(
        client, auth_headers, test_workspace,
        [_model("deepseek/deepseek-v4-flash"), _model("acme/plain")],
    )
    plain_id = next(m["id"] for m in provider["models"] if m["model_id"] == "acme/plain")
    db_session.add(Agent(workspace_id=test_workspace.id, name="Uses plain", llm_profile_id=plain_id,
                         system_prompt="x", params={}))
    await db_session.commit()

    state["catalog"] = {"deepseek/deepseek-v4-flash": _entry(context_window=200000, input_price=0.3)}
    response = await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    models = {m["model_id"]: m for m in body["models"]}
    assert models["deepseek/deepseek-v4-flash"]["context_window"] == 200000
    assert models["deepseek/deepseek-v4-flash"]["input_price_per_million"] == 0.3
    assert models["acme/plain"]["status"] == "retired"
    assert (body["added"], body["retired"]) == (0, 1)
    assert len((await db_session.execute(select(LlmProfile))).scalars().all()) == 2
    agents = await client.get(f"/api/workspaces/{test_workspace.id}/agents", headers=auth_headers)
    assert agents.status_code == 200


@pytest.mark.asyncio
async def test_openrouter_sync_with_an_empty_catalogue_changes_nothing(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = await _save(client, auth_headers, test_workspace, [_model("deepseek/deepseek-v4-flash")])
    state["catalog"] = {}
    response = await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_editing_a_connection_with_a_retired_model_keeps_it_retired(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = await _save(
        client, auth_headers, test_workspace,
        [_model("deepseek/deepseek-v4-flash"), _model("acme/plain")],
    )
    state["catalog"] = {"deepseek/deepseek-v4-flash": _entry()}
    synced = (await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)).json()
    rows = [
        _model(m["model_id"], id=m["id"], name=m["name"], context_window=m["context_window"],
               max_output_tokens=m["max_output_tokens"],
               input_price_per_million=m["input_price_per_million"],
               output_price_per_million=m["output_price_per_million"],
               cache_price_per_million=m["cache_price_per_million"])
        for m in synced["models"]
    ]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(rows, name="Renamed", api_key=""),
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    models = {m["model_id"]: m for m in response.json()["provider"]["models"]}
    assert response.json()["provider"]["name"] == "Renamed"
    assert models["acme/plain"]["status"] == "retired"
    assert models["deepseek/deepseek-v4-flash"]["status"] == "verified"
