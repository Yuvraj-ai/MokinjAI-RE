"""Hosted providers (OpenAI, Anthropic, Gemini): discovery on test, sources, sync."""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.config import get_settings
from app.models.agent import Agent
from app.models.llm_profile import LlmProfile
from app.models.llm_provider import LlmProviderConnection
from app.services.model_catalog import CatalogEntry
from app.services.provider_models import ListedModel, ListResult


@pytest.fixture
def encryption_key():
    settings = get_settings()
    previous = getattr(settings, "LLM_ENCRYPTION_KEY", "")
    settings.LLM_ENCRYPTION_KEY = Fernet.generate_key().decode()
    yield settings.LLM_ENCRYPTION_KEY
    settings.LLM_ENCRYPTION_KEY = previous


def _url(workspace, suffix=""):
    return f"/api/workspaces/{workspace.id}/llm-providers{suffix}"


def _listed(model_id, **kw):
    base = dict(display_name=None, context_window=None, max_output_tokens=None, chat=None)
    base.update(kw)
    return ListedModel(model_id=model_id, **base)


def _entry(**kw):
    base = dict(
        name=None, context_window=None, max_output_tokens=None,
        input_price=None, output_price=None, cache_read_price=None, text_output=True,
    )
    base.update(kw)
    return CatalogEntry(**base)


CATALOG = {
    "anthropic/claude-a": _entry(
        name="Claude A", context_window=1, input_price=3.0, output_price=15.0, cache_read_price=0.3
    ),
}
LISTED = [
    _listed("claude-a", display_name="Claude A", context_window=200000, max_output_tokens=64000),
    _listed("claude-nolimit"),
]


def _patch(monkeypatch, listed=LISTED, catalog=CATALOG, result=None):
    state = {"listed": list(listed), "catalog": catalog, "calls": 0}

    async def fake_list(*, provider, api_key, transport=None):
        state["calls"] += 1
        if result is not None:
            return result
        return ListResult(True, models=list(state["listed"]))

    async def fake_catalog(**_):
        if isinstance(state["catalog"], Exception):
            raise state["catalog"]
        return state["catalog"]

    async def no_probe(**_):
        raise AssertionError("hosted providers must not run completion probes")

    monkeypatch.setattr("app.routers.llm_providers.list_provider_models", fake_list)
    monkeypatch.setattr("app.routers.llm_providers.load_openrouter", fake_catalog)
    monkeypatch.setattr("app.routers.llm_providers.check_connection", no_probe)
    monkeypatch.setattr("app.routers.llm_providers.probe_models", no_probe)
    return state


def _body(**overrides):
    payload = {"name": "Anthropic", "provider": "anthropic", "api_key": "sk-ant-key"}
    payload.update(overrides)
    return payload


async def _create(client, headers, workspace):
    response = await client.post(_url(workspace, "/test"), json=_body(), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _as_input(model, **changes):
    data = {
        "id": model["id"],
        "model_id": model["model_id"],
        "name": model["name"],
        "context_window": model["context_window"],
        "compaction_at_tokens": model["compaction_at_tokens"],
        "max_output_tokens": model["max_output_tokens"],
        "input_price_per_million": model["input_price_per_million"],
        "output_price_per_million": model["output_price_per_million"],
        "cache_price_per_million": model["cache_price_per_million"],
        "sources": model["sources"],
        "default_window": model["default_window"],
        "input_modalities": model["input_modalities"],
        "inputs_unconfirmed": model["inputs_unconfirmed"],
    }
    data.update(changes)
    return data


@pytest.mark.asyncio
async def test_create_saves_every_discovered_model_without_probes(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    body = await _create(client, auth_headers, test_workspace)
    assert body["saved"] is True
    assert body["connection"]["ok"] is True
    models = {m["model_id"]: m for m in body["provider"]["models"]}
    assert set(models) == {"claude-a", "claude-nolimit"}
    assert {m["status"] for m in models.values()} == {"verified"}
    a = models["claude-a"]
    assert a["context_window"] == 200000 and a["max_output_tokens"] == 64000
    assert a["input_price_per_million"] == 3.0 and a["cache_price_per_million"] == 0.3
    assert a["sources"] == {"limits": "anthropic", "prices": "openrouter"}
    assert a["default_window"] is False
    assert [m["model_id"] for m in body["models"]] == [m["model_id"] for m in body["provider"]["models"]]
    assert "sk-ant-key" not in str(body)
    conn = (await db_session.execute(select(LlmProviderConnection))).scalar_one()
    assert conn.status == "verified" and conn.base_url is None


@pytest.mark.asyncio
async def test_model_without_a_window_gets_the_default_and_is_reported(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    body = await _create(client, auth_headers, test_workspace)
    models = {m["model_id"]: m for m in body["provider"]["models"]}
    nolimit = models["claude-nolimit"]
    assert nolimit["context_window"] == 120_000
    assert nolimit["compaction_at_tokens"] == 96_000
    assert nolimit["default_window"] is True
    assert nolimit["sources"] == {}
    assert body["defaulted"] == ["claude-nolimit"]


@pytest.mark.asyncio
async def test_openrouter_failure_does_not_block_the_save(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, catalog=RuntimeError("boom"))
    body = await _create(client, auth_headers, test_workspace)
    assert body["saved"] is True
    a = {m["model_id"]: m for m in body["provider"]["models"]}["claude-a"]
    assert a["input_price_per_million"] == 0.0
    assert a["sources"] == {"limits": "anthropic"}


@pytest.mark.asyncio
async def test_failed_listing_saves_nothing(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, result=ListResult(False, "api_key", "The API key was rejected (HTTP 401)"))
    response = await client.post(_url(test_workspace, "/test"), json=_body(), headers=auth_headers)
    body = response.json()
    assert body["saved"] is False
    assert body["connection"] == {
        "ok": False, "field": "api_key", "error": "The API key was rejected (HTTP 401)",
    }
    assert body["provider"] is None
    assert (await db_session.execute(select(LlmProviderConnection))).first() is None
    assert (await db_session.execute(select(LlmProfile))).first() is None


@pytest.mark.asyncio
async def test_update_keeps_user_values_and_sources_and_retires_unlisted(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    created = await _create(client, auth_headers, test_workspace)
    provider = created["provider"]
    a, nolimit = sorted(provider["models"], key=lambda m: m["model_id"])
    state["listed"] = [_listed("claude-a", context_window=999)]  # claude-nolimit dropped

    edited = _as_input(a, name="My Claude", input_price_per_million=9.0, sources={"limits": "anthropic"})
    kept = _as_input(nolimit)
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(api_key="", models=[edited, kept]),
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["saved"] is True
    models = {m["model_id"]: m for m in body["provider"]["models"]}
    assert models["claude-a"]["name"] == "My Claude"
    assert models["claude-a"]["input_price_per_million"] == 9.0
    assert models["claude-a"]["context_window"] == 200000  # the user's value, not the new list's
    assert models["claude-a"]["sources"] == {"limits": "anthropic"}
    assert models["claude-a"]["status"] == "verified"
    assert models["claude-nolimit"]["status"] == "retired"
    assert models["claude-nolimit"]["usable"] is False
    assert models["claude-nolimit"]["default_window"] is True
    assert body["defaulted"] == ["claude-nolimit"]
    assert (await db_session.execute(select(LlmProfile))).scalars().all().__len__() == 2


@pytest.mark.asyncio
async def test_update_never_deletes_a_model_missing_from_the_provider_list(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    state["listed"] = []
    models = [_as_input(m) for m in provider["models"]]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(api_key="", models=models),
        headers=auth_headers,
    )
    assert response.status_code == 400
    rows = (await db_session.execute(select(LlmProfile))).scalars().all()
    assert len(rows) == 2 and {r.status for r in rows} == {"verified"}


@pytest.mark.asyncio
async def test_invalid_source_name_is_422(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    bad = _as_input(provider["models"][0], sources={"limits": "my-own-guess"})
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(api_key="", models=[bad]),
        headers=auth_headers,
    )
    assert response.status_code == 422
    bad_group = _as_input(provider["models"][0], sources={"names": "openrouter"})
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(api_key="", models=[bad_group]),
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_custom_with_no_models_is_400(client, auth_headers, test_workspace, encryption_key):
    response = await client.post(
        _url(test_workspace, "/test"),
        json={"name": "C", "provider": "custom", "base_url": "https://x.example/v1", "api_key": "k"},
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Add at least one model"


@pytest.mark.asyncio
async def test_sync_adds_refreshes_retires_and_leaves_edited_groups(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    a, nolimit = sorted(provider["models"], key=lambda m: m["model_id"])

    # The user edits claude-a's prices (drops the prices source) and keeps the limits source.
    row = (
        await db_session.execute(select(LlmProfile).where(LlmProfile.id == a["id"]))
    ).scalar_one()
    row.input_price_per_million = 9.0
    row.metadata_sources = {"limits": "anthropic"}
    await db_session.commit()

    state["listed"] = [
        _listed("claude-a", display_name="Claude A", context_window=300000, max_output_tokens=70000),
        _listed("claude-new", context_window=50000),
    ]
    response = await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["added"], body["retired"]) == (1, 1)
    models = {m["model_id"]: m for m in body["models"]}
    assert models["claude-a"]["context_window"] == 300000
    assert models["claude-a"]["max_output_tokens"] == 70000
    assert models["claude-a"]["input_price_per_million"] == 9.0  # edited group untouched
    assert models["claude-a"]["sources"] == {"limits": "anthropic"}
    assert models["claude-new"]["status"] == "verified"
    assert models["claude-new"]["context_window"] == 50000
    assert models["claude-nolimit"]["status"] == "retired"
    assert len((await db_session.execute(select(LlmProfile))).scalars().all()) == 3

    # Listed again: back to verified; never deleted in between.
    state["listed"] = [_listed("claude-nolimit"), _listed("claude-a", context_window=300000)]
    again = (await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)).json()
    again_models = {m["model_id"]: m for m in again["models"]}
    assert again_models["claude-nolimit"]["status"] == "verified"
    assert again_models["claude-new"]["status"] == "retired"
    assert (again["added"], again["retired"]) == (0, 1)


@pytest.mark.asyncio
async def test_sync_replaces_a_default_window_when_a_real_one_appears(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    state["listed"] = [_listed("claude-nolimit", context_window=400000), _listed("claude-a")]
    body = (await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)).json()
    nolimit = {m["model_id"]: m for m in body["models"]}["claude-nolimit"]
    assert nolimit["context_window"] == 400000
    assert nolimit["default_window"] is False
    assert nolimit["sources"] == {"limits": "anthropic"}


@pytest.mark.asyncio
async def test_sync_on_custom_is_400(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    async def ok_check(**_):
        from app.services.llm_probe import ConnectionCheck
        return ConnectionCheck("ok")

    async def ok_probe(**kw):
        from app.services.llm_probe import ModelProbe
        return [ModelProbe(m, True, None, False) for m in kw["model_ids"]]

    monkeypatch.setattr("app.routers.llm_providers.check_connection", ok_check)
    monkeypatch.setattr("app.routers.llm_providers.probe_models", ok_probe)
    model = {
        "model_id": "m", "name": "m", "context_window": 1000,
        "input_price_per_million": 0, "output_price_per_million": 0, "cache_price_per_million": 0,
    }
    created = await client.post(
        _url(test_workspace, "/test"),
        json={"name": "C", "provider": "custom", "base_url": "https://x.example/v1",
              "api_key": "k", "models": [model]},
        headers=auth_headers,
    )
    pid = created.json()["provider"]["id"]
    response = await client.post(_url(test_workspace, f"/{pid}/sync"), headers=auth_headers)
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_sync_requires_editor(
    client, auth_headers, viewer_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    response = await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=viewer_headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_retired_model_is_not_offered_and_agents_get_an_issue(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    a = {m["model_id"]: m for m in provider["models"]}["claude-a"]
    agent = Agent(workspace_id=test_workspace.id, name="Helper", llm_profile_id=a["id"], system_prompt="Hi")
    db_session.add(agent)
    await db_session.commit()

    state["listed"] = [_listed("claude-nolimit")]
    await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)

    options = await client.get(
        f"/api/workspaces/{test_workspace.id}/agents/options", headers=auth_headers
    )
    assert a["id"] not in {o["id"] for o in options.json()["llm_profiles"]}
    fetched = await client.get(
        f"/api/workspaces/{test_workspace.id}/agents/{agent.id}", headers=auth_headers
    )
    assert "The selected model is retired." in fetched.json()["issues"]


@pytest.mark.asyncio
async def test_duplicate_listed_id_creates_and_syncs_one_row(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch, listed=[_listed("claude-a", context_window=10), _listed("claude-a", context_window=20)])
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    assert [m["model_id"] for m in provider["models"]] == ["claude-a"]
    state["listed"] = [_listed("claude-a"), _listed("claude-n", context_window=5), _listed("claude-n", context_window=6)]
    response = await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 1
    assert len((await db_session.execute(select(LlmProfile))).scalars().all()) == 2


@pytest.mark.asyncio
async def test_sync_fills_empty_groups_without_a_source(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    nolimit = {m["model_id"]: m for m in provider["models"]}["claude-nolimit"]
    assert nolimit["sources"] == {} and nolimit["input_price_per_million"] == 0
    state["catalog"] = {
        "anthropic/claude-nolimit": _entry(input_price=1.0, output_price=2.0, max_output_tokens=4000)
    }
    state["listed"] = [_listed("claude-nolimit"), _listed("claude-a")]
    body = (await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)).json()
    row = {m["model_id"]: m for m in body["models"]}["claude-nolimit"]
    assert row["input_price_per_million"] == 1.0 and row["output_price_per_million"] == 2.0
    assert row["max_output_tokens"] == 4000
    assert row["sources"] == {"limits": "openrouter", "prices": "openrouter"}
    assert row["default_window"] is True


@pytest.mark.asyncio
async def test_sync_leaves_changed_groups_without_a_source(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    nolimit = {m["model_id"]: m for m in provider["models"]}["claude-nolimit"]
    row = (await db_session.execute(select(LlmProfile).where(LlmProfile.id == nolimit["id"]))).scalar_one()
    row.input_price_per_million = 2.5
    row.context_window = 50000
    row.compaction_at_tokens = 40000
    row.metadata_sources = None
    await db_session.commit()
    state["catalog"] = {
        "anthropic/claude-nolimit": _entry(input_price=1.0, output_price=2.0, max_output_tokens=4000)
    }
    state["listed"] = [_listed("claude-nolimit"), _listed("claude-a")]
    body = (await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)).json()
    out = {m["model_id"]: m for m in body["models"]}["claude-nolimit"]
    assert out["input_price_per_million"] == 2.5 and out["output_price_per_million"] == 0
    assert out["context_window"] == 50000 and out["max_output_tokens"] is None
    assert out["sources"] == {}


@pytest.mark.asyncio
async def test_hand_added_model_with_blank_window_is_defaulted(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, listed=[_listed("claude-a", context_window=200000), _listed("claude-zz")])
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    models = [_as_input(m) for m in provider["models"]]
    models.append({
        "model_id": "claude-hand", "name": "Hand", "context_window": None,
        "input_price_per_million": 0, "output_price_per_million": 0, "cache_price_per_million": 0,
    })
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(api_key="", models=models), headers=auth_headers,
    )
    body = response.json()
    hand = {m["model_id"]: m for m in body["provider"]["models"]}["claude-hand"]
    assert hand["context_window"] == 120_000 and hand["default_window"] is True
    assert "claude-hand" in body["defaulted"]


@pytest.mark.asyncio
async def test_update_without_models_field_keeps_models_and_empty_list_removes(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    state["listed"] = [_listed("claude-a")]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"), json=_body(api_key=""), headers=auth_headers
    )
    assert response.status_code == 200, response.text
    statuses = {m["model_id"]: m["status"] for m in response.json()["provider"]["models"]}
    assert statuses == {"claude-a": "verified", "claude-nolimit": "retired"}
    assert len((await db_session.execute(select(LlmProfile))).scalars().all()) == 2

    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"), json=_body(api_key="", models=[]), headers=auth_headers
    )
    assert response.json()["provider"]["models"] == []
    assert len((await db_session.execute(select(LlmProfile))).scalars().all()) == 0


@pytest.mark.asyncio
async def test_sync_with_failed_listing_changes_nothing(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    _patch(monkeypatch, result=ListResult(False, "api_key", "The API key was rejected (HTTP 401)"))
    response = await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)
    assert response.status_code == 400
    assert "rejected" in response.text
    rows = (await db_session.execute(select(LlmProfile))).scalars().all()
    assert len(rows) == 2 and {r.status for r in rows} == {"verified"}


@pytest.mark.asyncio
async def test_custom_with_more_than_50_models_is_400(client, auth_headers, test_workspace, encryption_key):
    models = [{"model_id": f"m{i}", "name": f"M{i}", "context_window": 1000,
               "input_price_per_million": 0, "output_price_per_million": 0, "cache_price_per_million": 0}
              for i in range(51)]
    response = await client.post(
        _url(test_workspace, "/test"),
        json={"name": "C", "provider": "custom", "base_url": "https://x.example/v1", "api_key": "k", "models": models},
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "A custom connection can have at most 50 models"


@pytest.mark.asyncio
async def test_models_are_sorted_by_name_then_id(client, auth_headers, test_workspace, encryption_key, monkeypatch):
    listed = [
        _listed(f"m-{n}", display_name=name, context_window=1000)
        for n, name in [(1, "zeta"), (2, "Alpha"), (3, "beta"), (4, "alpha")]
    ]
    _patch(monkeypatch, listed=listed, catalog={})
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    assert [m["model_id"] for m in provider["models"]] == ["m-2", "m-4", "m-3", "m-1"]


@pytest.mark.asyncio
async def test_sync_with_zero_chat_models_changes_nothing(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    state["listed"] = []
    response = await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "The provider returned no models for this key; nothing was changed"
    rows = (await db_session.execute(select(LlmProfile))).scalars().all()
    assert len(rows) == 2 and {r.status for r in rows} == {"verified"}


@pytest.mark.asyncio
async def test_hosted_update_with_zero_chat_models_changes_nothing(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state = _patch(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    state["listed"] = []
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"), json=_body(api_key=""), headers=auth_headers
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "The provider returned no models for this key; nothing was changed"
    rows = (await db_session.execute(select(LlmProfile))).scalars().all()
    assert len(rows) == 2 and {r.status for r in rows} == {"verified"}


@pytest.mark.asyncio
async def test_hosted_create_with_zero_chat_models_is_not_saved(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, listed=[])
    response = await client.post(_url(test_workspace, "/test"), json=_body(), headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["saved"] is False
    assert body["connection"]["ok"] is False
    assert body["connection"]["field"] == "api_key"
    assert body["connection"]["error"] == "This key has no chat models available"
    assert (await db_session.execute(select(LlmProviderConnection))).scalars().all() == []


# --- model Inputs (Text, Image) -------------------------------------------------------

INPUT_LISTED = [
    _listed("claude-a", display_name="Claude A", context_window=200000, max_output_tokens=64000, image_input=True),
    _listed("claude-nolimit"),
]


async def _post_models(client, headers, workspace, provider, models):
    response = await client.post(
        _url(workspace, f"/{provider['id']}/test"),
        json=_body(api_key="", models=models),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _create_with_inputs(client, headers, workspace, monkeypatch):
    state = _patch(monkeypatch, listed=INPUT_LISTED)
    created = await _create(client, headers, workspace)
    models = {m["model_id"]: m for m in created["provider"]["models"]}
    return state, created, models["claude-a"], models["claude-nolimit"]


@pytest.mark.asyncio
async def test_create_stores_modalities_source_and_flag(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    assert a["input_modalities"] == ["text", "image"]
    assert a["sources"]["inputs"] == "anthropic"
    assert a["inputs_unconfirmed"] is False
    assert nolimit["input_modalities"] == ["text"]
    assert "inputs" not in nolimit["sources"]
    assert nolimit["inputs_unconfirmed"] is True
    row = (
        await db_session.execute(select(LlmProfile).where(LlmProfile.model_id == "claude-nolimit"))
    ).scalar_one()
    assert row.metadata_sources["inputs_unconfirmed"] is True
    assert created["inputs_unconfirmed"] == ["claude-nolimit"]


@pytest.mark.asyncio
async def test_update_without_input_modalities_keeps_stored_inputs_source_and_flag(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    models = []
    for m in (a, nolimit):
        data = _as_input(m)
        data.pop("input_modalities")
        data.pop("inputs_unconfirmed")
        models.append(data)
    body = await _post_models(client, auth_headers, test_workspace, created["provider"], models)
    after = {m["model_id"]: m for m in body["provider"]["models"]}
    assert after["claude-a"]["input_modalities"] == ["text", "image"]
    assert after["claude-a"]["sources"]["inputs"] == "anthropic"
    assert after["claude-nolimit"]["inputs_unconfirmed"] is True
    assert after["claude-nolimit"]["input_modalities"] == ["text"]


@pytest.mark.asyncio
async def test_update_with_changed_inputs_drops_source_and_flag_whatever_the_client_sent(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    models = [
        _as_input(nolimit, input_modalities=["text", "image"], inputs_unconfirmed=True),
        _as_input(a, input_modalities=["text"], sources=a["sources"]),
    ]
    body = await _post_models(client, auth_headers, test_workspace, created["provider"], models)
    after = {m["model_id"]: m for m in body["provider"]["models"]}
    assert after["claude-nolimit"]["input_modalities"] == ["text", "image"]
    assert after["claude-nolimit"]["inputs_unconfirmed"] is False
    assert "inputs" not in after["claude-nolimit"]["sources"]
    assert after["claude-a"]["input_modalities"] == ["text"]
    assert "inputs" not in after["claude-a"]["sources"]
    assert after["claude-a"]["inputs_unconfirmed"] is False
    assert body["inputs_unconfirmed"] == []


@pytest.mark.asyncio
async def test_update_with_equal_inputs_keeps_stored_source_and_flag(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    models = [_as_input(a, name="Renamed"), _as_input(nolimit)]
    body = await _post_models(client, auth_headers, test_workspace, created["provider"], models)
    after = {m["model_id"]: m for m in body["provider"]["models"]}
    assert after["claude-a"]["name"] == "Renamed"
    assert after["claude-a"]["sources"]["inputs"] == "anthropic"
    assert after["claude-nolimit"]["inputs_unconfirmed"] is True


@pytest.mark.asyncio
async def test_client_sent_inputs_source_and_flag_are_ignored(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    provider = created["provider"]
    # The creator edits both rows, so both become user-owned.
    edited = [
        _as_input(a, input_modalities=["text"]),
        _as_input(nolimit, input_modalities=["text", "image"]),
    ]
    body = await _post_models(client, auth_headers, test_workspace, provider, edited)
    owned = {m["model_id"]: m for m in body["provider"]["models"]}
    assert all("inputs" not in m["sources"] and not m["inputs_unconfirmed"] for m in owned.values())

    # (1) A user-owned row that claims a source and the flag stays user-owned.
    forged = [
        _as_input(owned["claude-a"], sources={"inputs": "openrouter"}, inputs_unconfirmed=True),
        _as_input(owned["claude-nolimit"]),
    ]
    body = await _post_models(client, auth_headers, test_workspace, provider, forged)
    after = {m["model_id"]: m for m in body["provider"]["models"]}
    assert "inputs" not in after["claude-a"]["sources"]
    assert after["claude-a"]["inputs_unconfirmed"] is False

    # (3) A new row that claims both stores neither.
    new = {
        "model_id": "claude-new",
        "name": "New",
        "context_window": 1000,
        "input_price_per_million": 0,
        "output_price_per_million": 0,
        "cache_price_per_million": 0,
        "sources": {"inputs": "openrouter"},
        "inputs_unconfirmed": True,
    }
    body = await _post_models(
        client, auth_headers, test_workspace, provider, [_as_input(m) for m in after.values()] + [new]
    )
    added = {m["model_id"]: m for m in body["provider"]["models"]}["claude-new"]
    assert "inputs" not in added["sources"]
    assert added["inputs_unconfirmed"] is False


@pytest.mark.asyncio
async def test_a_flagged_row_stays_flagged_when_the_client_clears_the_flag(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    models = [_as_input(a), _as_input(nolimit, inputs_unconfirmed=False)]
    body = await _post_models(client, auth_headers, test_workspace, created["provider"], models)
    after = {m["model_id"]: m for m in body["provider"]["models"]}
    assert after["claude-nolimit"]["inputs_unconfirmed"] is True


@pytest.mark.asyncio
async def test_hand_added_hosted_row_is_user_owned(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    new = {
        "model_id": "claude-hand",
        "name": "Hand",
        "context_window": 1000,
        "input_price_per_million": 0,
        "output_price_per_million": 0,
        "cache_price_per_million": 0,
        "input_modalities": ["text", "image"],
    }
    models = [_as_input(a), _as_input(nolimit), new]
    body = await _post_models(client, auth_headers, test_workspace, created["provider"], models)
    hand = {m["model_id"]: m for m in body["provider"]["models"]}["claude-hand"]
    assert hand["input_modalities"] == ["text", "image"]
    assert "inputs" not in hand["sources"]
    assert hand["inputs_unconfirmed"] is False


# --- Sync and model Inputs ------------------------------------------------------------


async def _sync(client, headers, workspace, provider):
    response = await client.post(_url(workspace, f"/{provider['id']}/sync"), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _by_id(body):
    return {m["model_id"]: m for m in body["models"]}


@pytest.mark.asyncio
async def test_sync_fills_a_flagged_row_and_pops_the_flag(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    state["listed"] = [INPUT_LISTED[0], _listed("claude-nolimit", image_input=True)]
    body = await _sync(client, auth_headers, test_workspace, created["provider"])
    row = _by_id(body)["claude-nolimit"]
    assert row["input_modalities"] == ["text", "image"]
    assert row["sources"]["inputs"] == "anthropic"
    assert row["inputs_unconfirmed"] is False
    stored = (
        await db_session.execute(select(LlmProfile).where(LlmProfile.model_id == "claude-nolimit"))
    ).scalar_one()
    await db_session.refresh(stored)
    assert "inputs_unconfirmed" not in stored.metadata_sources


@pytest.mark.asyncio
async def test_sync_refreshes_a_sourced_row(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    state, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    state["listed"] = [
        _listed("claude-a", context_window=200000, max_output_tokens=64000, image_input=False),
        INPUT_LISTED[1],
    ]
    body = await _sync(client, auth_headers, test_workspace, created["provider"])
    row = _by_id(body)["claude-a"]
    assert row["input_modalities"] == ["text"]
    assert row["sources"]["inputs"] == "anthropic"


@pytest.mark.asyncio
async def test_sync_never_touches_a_user_owned_row(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    row = (await db_session.execute(select(LlmProfile).where(LlmProfile.id == a["id"]))).scalar_one()
    row.metadata_sources = {"limits": "anthropic"}
    row.input_modalities = ["text", "image"]
    await db_session.commit()
    state["listed"] = [
        _listed("claude-a", context_window=200000, max_output_tokens=64000, image_input=False),
        INPUT_LISTED[1],
    ]
    body = await _sync(client, auth_headers, test_workspace, created["provider"])
    after = _by_id(body)["claude-a"]
    assert after["input_modalities"] == ["text", "image"]
    assert "inputs" not in after["sources"]
    assert after["inputs_unconfirmed"] is False


@pytest.mark.asyncio
async def test_sync_without_an_answer_keeps_a_flagged_row_flagged(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    state, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    body = await _sync(client, auth_headers, test_workspace, created["provider"])
    row = _by_id(body)["claude-nolimit"]
    assert row["inputs_unconfirmed"] is True
    assert row["input_modalities"] == ["text"]


@pytest.mark.asyncio
async def test_sync_adds_a_new_model_with_its_inputs(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    state, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    state["listed"] = [*INPUT_LISTED, _listed("claude-new", context_window=50000, image_input=True)]
    body = await _sync(client, auth_headers, test_workspace, created["provider"])
    row = _by_id(body)["claude-new"]
    assert row["input_modalities"] == ["text", "image"]
    assert row["sources"]["inputs"] == "anthropic"


@pytest.mark.asyncio
async def test_sync_after_the_migration_data_step_fills_flagged_rows(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    state, created, a, nolimit = await _create_with_inputs(client, auth_headers, test_workspace, monkeypatch)
    row = (await db_session.execute(select(LlmProfile).where(LlmProfile.id == a["id"]))).scalar_one()
    row.metadata_sources = {"inputs_unconfirmed": True}  # the shape the data step writes
    row.input_modalities = ["text"]
    await db_session.commit()
    body = await _sync(client, auth_headers, test_workspace, created["provider"])
    after = _by_id(body)["claude-a"]
    assert after["input_modalities"] == ["text", "image"]
    assert after["sources"]["inputs"] == "anthropic"
    assert after["inputs_unconfirmed"] is False


def _lc_levels(monkeypatch, levels=("low", "high")):
    monkeypatch.setattr(
        "app.services.model_discovery.lookup_profile",
        lambda provider, model_id: {"reasoning_effort_levels": list(levels)},
    )


@pytest.mark.asyncio
async def test_hosted_save_fills_levels_from_langchain_with_source(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    _lc_levels(monkeypatch)
    models = (await _create(client, auth_headers, test_workspace))["provider"]["models"]
    a = next(m for m in models if m["model_id"] == "claude-a")
    assert a["reasoning_levels"] == [
        {"level": "low", "api_value": "low"},
        {"level": "high", "api_value": "high"},
    ]
    assert a["sources"]["reasoning"] == "langchain"


@pytest.mark.asyncio
async def test_editing_levels_drops_reasoning_source(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    _lc_levels(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    a, nolimit = sorted(provider["models"], key=lambda m: m["model_id"])
    edited = _as_input(a, reasoning_levels=[{"level": "high", "api_value": "max-ish"}])
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(api_key="", models=[edited, _as_input(nolimit)]),
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    saved = {m["model_id"]: m for m in response.json()["provider"]["models"]}
    assert saved["claude-a"]["reasoning_levels"] == [{"level": "high", "api_value": "max-ish"}]
    assert "reasoning" not in saved["claude-a"]["sources"]
    assert saved["claude-nolimit"]["sources"].get("reasoning") == "langchain"


@pytest.mark.asyncio
async def test_sync_refreshes_only_rows_with_reasoning_source(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    _lc_levels(monkeypatch)
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    a, _nolimit = sorted(provider["models"], key=lambda m: m["model_id"])
    row = (
        await db_session.execute(select(LlmProfile).where(LlmProfile.id == a["id"]))
    ).scalar_one()
    row.reasoning_levels = [{"level": "high", "api_value": "mine"}]
    row.metadata_sources = {k: v for k, v in row.metadata_sources.items() if k != "reasoning"}
    await db_session.commit()

    _lc_levels(monkeypatch, levels=("low", "medium", "high"))
    body = (await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)).json()
    models = {m["model_id"]: m for m in body["models"]}
    assert models["claude-a"]["reasoning_levels"] == [{"level": "high", "api_value": "mine"}]
    assert [r["level"] for r in models["claude-nolimit"]["reasoning_levels"]] == ["low", "medium", "high"]


@pytest.mark.asyncio
async def test_sync_fills_a_hosted_row_whose_levels_were_never_set(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch)
    _lc_levels(monkeypatch, levels=())
    provider = (await _create(client, auth_headers, test_workspace))["provider"]
    rows = (await db_session.execute(select(LlmProfile))).scalars().all()
    assert all(r.reasoning_levels is None for r in rows)

    _lc_levels(monkeypatch, levels=("high",))
    body = (await client.post(_url(test_workspace, f"/{provider['id']}/sync"), headers=auth_headers)).json()
    assert all(m["reasoning_levels"] == [{"level": "high", "api_value": "high"}] for m in body["models"])
