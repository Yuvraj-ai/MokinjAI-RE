"""Provider connections: test-and-save, list and delete."""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.config import get_settings
from app.crypto import decrypt_api_key
from app.models.agent import Agent
from app.models.llm_profile import LlmProfile
from app.models.llm_provider import LlmProviderConnection
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.services.llm_probe import ConnectionCheck, ModelProbe


@pytest.fixture
def encryption_key():
    settings = get_settings()
    previous = getattr(settings, "LLM_ENCRYPTION_KEY", "")
    settings.LLM_ENCRYPTION_KEY = Fernet.generate_key().decode()
    yield settings.LLM_ENCRYPTION_KEY
    settings.LLM_ENCRYPTION_KEY = previous


def _model(model_id="m-one", **overrides):
    payload = {
        "model_id": model_id,
        "name": f"Name {model_id}",
        "context_window": 100000,
        "input_price_per_million": 1.0,
        "output_price_per_million": 2.0,
        "cache_price_per_million": 0.5,
    }
    payload.update(overrides)
    return payload


def _body(models=None, **overrides):
    payload = {
        "name": "My provider",
        "provider": "custom",
        "base_url": "https://llm.example/v1",
        "api_key": "sk-plain-key",
        "models": models if models is not None else [_model("m-one"), _model("m-two")],
    }
    payload.update(overrides)
    return payload


def _patch(monkeypatch, check, ok_ids=None, errors=None, auth=False):
    """check: ConnectionCheck. Models pass unless listed in `errors` (model_id -> text)."""
    errors = errors or {}
    seen = {"keys": []}

    async def fake_check(**kwargs):
        seen["keys"].append(kwargs["api_key"])
        return check

    async def fake_probe(**kwargs):
        return [
            ModelProbe(m, m not in errors, errors.get(m), auth and m in errors)
            for m in kwargs["model_ids"]
        ]

    monkeypatch.setattr("app.routers.llm_providers.check_connection", fake_check)
    monkeypatch.setattr("app.routers.llm_providers.probe_models", fake_probe)
    return seen


OK = ConnectionCheck("ok")


def _url(workspace, suffix=""):
    return f"/api/workspaces/{workspace.id}/llm-providers{suffix}"


async def _count(db_session):
    conns = (await db_session.execute(select(LlmProviderConnection))).scalars().all()
    models = (await db_session.execute(select(LlmProfile))).scalars().all()
    return len(conns), len(models)


async def _save(client, headers, workspace, **overrides):
    response = await client.post(_url(workspace, "/test"), json=_body(**overrides), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["saved"] is True
    return response.json()["provider"]


@pytest.mark.asyncio
async def test_all_pass_saves_verified_with_encrypted_key(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    response = await client.post(_url(test_workspace, "/test"), json=_body(), headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["saved"] is True
    assert body["connection"] == {"ok": True, "field": None, "error": None}
    assert [m["index"] for m in body["models"]] == [0, 1]
    assert all(m["ok"] for m in body["models"])
    provider = body["provider"]
    assert provider["status"] == "verified"
    assert provider["has_api_key"] is True
    assert {m["status"] for m in provider["models"]} == {"verified"}
    assert "sk-plain-key" not in response.text

    conn = (await db_session.execute(select(LlmProviderConnection))).scalar_one()
    assert conn.encrypted_api_key != b"sk-plain-key"
    assert decrypt_api_key(conn.encrypted_api_key) == "sk-plain-key"
    rows = (await db_session.execute(select(LlmProfile))).scalars().all()
    assert {r.provider for r in rows} == {"custom"}
    assert all(r.encrypted_api_key is None and r.base_url is None for r in rows)


@pytest.mark.asyncio
async def test_failed_check_on_api_key_saves_nothing(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, ConnectionCheck("failed", "api_key", "HTTP 401: bad key"))
    response = await client.post(
        _url(test_workspace, "/test"), json=_body(save_anyway=True), headers=auth_headers
    )
    body = response.json()
    assert body["saved"] is False
    assert body["connection"] == {"ok": False, "field": "api_key", "error": "HTTP 401: bad key"}
    assert body["provider"] is None
    assert await _count(db_session) == (0, 0)


@pytest.mark.asyncio
async def test_some_models_fail_without_save_anyway_saves_nothing(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK, errors={"m-two": "HTTP 404: no such model"})
    response = await client.post(_url(test_workspace, "/test"), json=_body(), headers=auth_headers)
    body = response.json()
    assert body["saved"] is False
    assert body["connection"]["ok"] is True
    assert [m["ok"] for m in body["models"]] == [True, False]
    assert body["models"][1]["error"] == "HTTP 404: no such model"
    assert await _count(db_session) == (0, 0)


@pytest.mark.asyncio
async def test_save_anyway_stores_failed_models(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK, errors={"m-two": "HTTP 404: no such model"})
    response = await client.post(
        _url(test_workspace, "/test"), json=_body(save_anyway=True), headers=auth_headers
    )
    body = response.json()
    assert body["saved"] is True
    by_id = {m["model_id"]: m for m in body["provider"]["models"]}
    assert by_id["m-one"]["status"] == "verified" and by_id["m-one"]["usable"] is True
    assert by_id["m-two"]["status"] == "failed"
    assert by_id["m-two"]["last_error"] == "HTTP 404: no such model"
    assert by_id["m-two"]["usable"] is False
    assert body["provider"]["status"] == "verified"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider,base_url,error,field",
    [
        ("custom", "https://x.example/v1", "HTTP 401: nope", "api_key"),
        ("custom", "https://x.example/v1", "Connection failed: refused", "base_url"),
        ("custom", "https://x.example/v1", "HTTP 502: bad gateway", "connection"),
    ],
)
async def test_inconclusive_check_with_every_model_auth_failure_is_a_connection_failure(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch,
    provider, base_url, error, field,
):
    _patch(
        monkeypatch,
        ConnectionCheck("inconclusive"),
        errors={"m-one": error, "m-two": error},
        auth=True,
    )
    response = await client.post(
        _url(test_workspace, "/test"),
        json=_body(provider=provider, base_url=base_url, save_anyway=True),
        headers=auth_headers,
    )
    body = response.json()
    assert body["saved"] is False
    assert body["connection"] == {"ok": False, "field": field, "error": error}
    assert await _count(db_session) == (0, 0)


@pytest.mark.asyncio
async def test_inconclusive_check_with_one_passing_model_is_verified(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, ConnectionCheck("inconclusive"), errors={"m-two": "HTTP 404: x"})
    response = await client.post(
        _url(test_workspace, "/test"), json=_body(save_anyway=True), headers=auth_headers
    )
    body = response.json()
    assert body["saved"] is True
    assert body["provider"]["status"] == "verified"


@pytest.mark.asyncio
async def test_inconclusive_check_all_non_auth_failures_save_anyway_is_unconfirmed(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    errors = {"m-one": "HTTP 404: x", "m-two": "HTTP 400: y"}
    _patch(monkeypatch, ConnectionCheck("inconclusive"), errors=errors)
    refused = await client.post(_url(test_workspace, "/test"), json=_body(), headers=auth_headers)
    assert refused.json()["saved"] is False
    response = await client.post(
        _url(test_workspace, "/test"), json=_body(save_anyway=True), headers=auth_headers
    )
    body = response.json()
    assert body["saved"] is True
    assert body["connection"]["ok"] is True
    assert body["provider"]["status"] == "unconfirmed"
    assert {m["status"] for m in body["provider"]["models"]} == {"failed"}


@pytest.mark.asyncio
async def test_update_with_blank_key_keeps_and_uses_old_key(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    seen = _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    models = [_model(m["model_id"], id=m["id"]) for m in provider["models"]]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=models, api_key="", name="Renamed"),
        headers=auth_headers,
    )
    assert response.json()["saved"] is True
    assert seen["keys"][-1] == "sk-plain-key"
    conn = (await db_session.execute(select(LlmProviderConnection))).scalar_one()
    await db_session.refresh(conn)
    assert conn.name == "Renamed"
    assert decrypt_api_key(conn.encrypted_api_key) == "sk-plain-key"


@pytest.mark.asyncio
async def test_update_matches_by_id_creates_new_and_deletes_absent(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    keep = provider["models"][0]
    models = [_model(keep["model_id"], id=keep["id"], name="Renamed model"), _model("m-new")]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=models, api_key=""),
        headers=auth_headers,
    )
    body = response.json()
    assert body["saved"] is True
    saved = {m["model_id"]: m for m in body["provider"]["models"]}
    assert set(saved) == {keep["model_id"], "m-new"}
    assert saved[keep["model_id"]]["id"] == keep["id"]
    assert saved[keep["model_id"]]["name"] == "Renamed model"
    assert await _count(db_session) == (1, 2)


@pytest.mark.asyncio
async def test_removing_a_model_an_agent_uses_is_refused(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    used, other = provider["models"]
    db_session.add(
        Agent(workspace_id=test_workspace.id, name="Helper", llm_profile_id=used["id"], system_prompt="Hi")
    )
    await db_session.commit()

    models = [_model(other["model_id"], id=other["id"], name="Changed")]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=models, api_key="", name="Changed provider"),
        headers=auth_headers,
    )
    assert response.status_code == 409
    assert "Helper" in response.json()["detail"]
    assert used["name"] in response.json()["detail"]
    assert await _count(db_session) == (1, 2)
    conn = (await db_session.execute(select(LlmProviderConnection))).scalar_one()
    await db_session.refresh(conn)
    assert conn.name == "My provider"


@pytest.mark.asyncio
async def test_provider_cannot_change_on_update(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(provider="anthropic", api_key=""),
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert "provider cannot be changed" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_custom_without_base_url_is_rejected(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    response = await client.post(
        _url(test_workspace, "/test"), json=_body(provider="custom", base_url=None), headers=auth_headers
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_list_returns_workspace_providers_with_models(
    client, auth_headers, viewer_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    await _save(client, auth_headers, test_workspace)
    response = await client.get(_url(test_workspace), headers=viewer_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert len(body["providers"][0]["models"]) == 2
    assert "sk-plain-key" not in response.text


@pytest.mark.asyncio
async def test_delete_removes_connection_and_models(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    response = await client.delete(_url(test_workspace, f"/{provider['id']}"), headers=auth_headers)
    assert response.status_code == 204
    assert await _count(db_session) == (0, 0)


@pytest.mark.asyncio
async def test_delete_is_refused_when_an_agent_uses_a_model(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    db_session.add(
        Agent(
            workspace_id=test_workspace.id,
            name="Helper",
            llm_profile_id=provider["models"][0]["id"],
            system_prompt="Hi",
        )
    )
    await db_session.commit()
    response = await client.delete(_url(test_workspace, f"/{provider['id']}"), headers=auth_headers)
    assert response.status_code == 409
    assert "Helper" in response.json()["detail"]
    assert await _count(db_session) == (1, 2)


@pytest.mark.asyncio
async def test_other_workspace_provider_is_not_found(
    client, auth_headers, test_workspace, test_user, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    other = Workspace(name="Other", owner_id=test_user.id)
    db_session.add(other)
    await db_session.commit()
    db_session.add(WorkspaceMember(workspace_id=other.id, user_id=test_user.id, role="owner"))
    await db_session.commit()

    deleted = await client.delete(_url(other, f"/{provider['id']}"), headers=auth_headers)
    assert deleted.status_code == 404
    tested = await client.post(
        _url(other, f"/{provider['id']}/test"), json=_body(), headers=auth_headers
    )
    assert tested.status_code == 404
    listed = await client.get(_url(other), headers=auth_headers)
    assert listed.json()["total"] == 0


@pytest.mark.asyncio
async def test_viewer_cannot_test_or_delete(
    client, viewer_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    tested = await client.post(_url(test_workspace, "/test"), json=_body(), headers=viewer_headers)
    assert tested.status_code == 403
    deleted = await client.delete(_url(test_workspace, "/nope"), headers=viewer_headers)
    assert deleted.status_code == 403


@pytest.mark.asyncio
async def test_blank_key_with_unreadable_stored_key_is_a_400(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    conn = (await db_session.execute(select(LlmProviderConnection))).scalar_one()
    conn.encrypted_api_key = b"garbage"
    await db_session.commit()
    models = [_model(m["model_id"], id=m["id"], name="Changed") for m in provider["models"]]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=models, api_key="", name="Renamed"),
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert "The stored API key cannot be read; enter the key again" in response.text
    await db_session.refresh(conn)
    assert conn.name == "My provider"
    assert await _count(db_session) == (1, 2)


@pytest.mark.asyncio
async def test_update_with_same_id_twice_is_a_400(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    first = provider["models"][0]
    models = [_model("a-one", id=first["id"]), _model("a-two", id=first["id"])]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=models, api_key=""),
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert "Each model can appear only once" in response.text


@pytest.mark.asyncio
async def test_update_with_same_model_id_twice_is_a_400(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=[_model("dup"), _model("dup")], api_key=""),
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert "Model dup is listed twice" in response.text


@pytest.mark.asyncio
async def test_swapping_model_ids_between_rows_is_not_a_500(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(client, auth_headers, test_workspace)
    a, b = provider["models"]
    models = [_model(b["model_id"], id=a["id"]), _model(a["model_id"], id=b["id"])]
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=models, api_key=""),
        headers=auth_headers,
    )
    assert response.status_code == 409
    assert "Two models in this connection have the same model ID" in response.text


# --- model Inputs (Text, Image) -------------------------------------------------------


@pytest.mark.asyncio
async def test_custom_model_input_modalities_round_trip(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(
        client,
        auth_headers,
        test_workspace,
        models=[_model("m-one", input_modalities=["image"]), _model("m-two")],
    )
    by_id = {m["model_id"]: m for m in provider["models"]}
    assert by_id["m-one"]["input_modalities"] == ["text", "image"]
    assert by_id["m-two"]["input_modalities"] == ["text"]
    assert by_id["m-one"]["inputs_unconfirmed"] is False
    listed = (await client.get(_url(test_workspace), headers=auth_headers)).json()
    again = {m["model_id"]: m for m in listed["providers"][0]["models"]}
    assert again["m-one"]["input_modalities"] == ["text", "image"]
    assert again["m-two"]["input_modalities"] == ["text"]


@pytest.mark.asyncio
async def test_unknown_input_modality_is_422(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    response = await client.post(
        _url(test_workspace, "/test"),
        json=_body(models=[_model("m-one", input_modalities=["audio"])]),
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_custom_update_without_input_modalities_keeps_the_stored_value(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(
        client, auth_headers, test_workspace, models=[_model("m-one", input_modalities=["image"])]
    )
    model = provider["models"][0]
    resend = _model("m-one", id=model["id"])
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=[resend], api_key=""),
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    row = (await db_session.execute(select(LlmProfile))).scalar_one()
    assert row.input_modalities == ["text", "image"]


@pytest.mark.asyncio
async def test_custom_ignores_sources_and_the_unconfirmed_flag(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(
        client,
        auth_headers,
        test_workspace,
        models=[_model("m-one", sources={"inputs": "openrouter"}, inputs_unconfirmed=True)],
    )
    row = (await db_session.execute(select(LlmProfile))).scalar_one()
    assert row.metadata_sources is None
    model = provider["models"][0]
    assert model["sources"] == {}
    assert model["inputs_unconfirmed"] is False


def test_response_sources_filter_accepts_the_inputs_group_and_hides_the_flags():
    from app.routers.llm_providers import _model_response
    from unit_tests.factories import build_model

    model = build_model(
        "w",
        provider="anthropic",
        metadata_sources={
            "limits": "openai",
            "inputs": "openrouter",
            "default_window": True,
            "inputs_unconfirmed": True,
        },
        input_modalities=["text", "image"],
    )
    model.id = "id-1"
    response = _model_response(model)
    assert response.sources == {"limits": "openai", "inputs": "openrouter"}
    assert response.default_window is True
    assert response.inputs_unconfirmed is True
    assert response.input_modalities == ["text", "image"]


def test_response_for_a_legacy_row_is_plain():
    from app.routers.llm_providers import _model_response
    from unit_tests.factories import build_model

    legacy = build_model("w", metadata_sources=None, input_modalities=["image"])
    legacy.id = "id-1"
    response = _model_response(legacy)
    assert response.input_modalities == ["text", "image"]
    assert response.sources == {}
    assert response.inputs_unconfirmed is False

    corrupt = build_model("w", provider="custom", input_modalities="junk")
    corrupt.id = "id-2"
    assert _model_response(corrupt).input_modalities == ["text"]


LEVELS = [{"level": "off", "api_value": ""}, {"level": "high", "api_value": "high"}]


@pytest.mark.asyncio
async def test_custom_model_saves_reasoning_levels(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(
        client, auth_headers, test_workspace, models=[_model("m-one", reasoning_levels=LEVELS)]
    )
    expected = [{"level": "off", "api_value": None}, {"level": "high", "api_value": "high"}]
    assert provider["models"][0]["reasoning_levels"] == expected
    assert "reasoning" not in provider["models"][0]["sources"]
    db_session.expire_all()
    row = (await db_session.execute(select(LlmProfile))).scalar_one()
    assert row.reasoning_levels == expected


@pytest.mark.asyncio
async def test_invalid_reasoning_levels_answer_400_naming_level(
    client, auth_headers, test_workspace, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    response = await client.post(
        _url(test_workspace, "/test"),
        json=_body(models=[_model("m-one", reasoning_levels=[{"level": "ultra", "api_value": "u"}])]),
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert "ultra" in response.text


@pytest.mark.asyncio
async def test_custom_update_without_levels_keeps_the_stored_value(
    client, auth_headers, test_workspace, db_session, encryption_key, monkeypatch
):
    _patch(monkeypatch, OK)
    provider = await _save(
        client, auth_headers, test_workspace, models=[_model("m-one", reasoning_levels=LEVELS)]
    )
    resend = _model("m-one", id=provider["models"][0]["id"])
    response = await client.post(
        _url(test_workspace, f"/{provider['id']}/test"),
        json=_body(models=[resend], api_key=""),
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    row = (await db_session.execute(select(LlmProfile))).scalar_one()
    assert [r["level"] for r in row.reasoning_levels] == ["off", "high"]
