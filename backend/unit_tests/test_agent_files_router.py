"""Agents API: create, update and read the three file switches."""

import pytest
import pytest_asyncio

from app.models.agent import Agent
from unit_tests.test_agents_router import make_profile, payload, url


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


@pytest_asyncio.fixture
async def profile(db_session, test_workspace):
    return await make_profile(db_session, test_workspace.id)


async def _row(db_session, agent_id: str) -> Agent:
    db_session.expire_all()
    return await db_session.get(Agent, agent_id)


async def test_create_stores_and_returns_the_switches(
    client, db_session, test_workspace, auth_headers, profile
):
    base = url(test_workspace.id)
    sent = {"media_upload": ["image"], "document_upload": True}
    created = await client.post(base, json=payload(profile.id, files=sent), headers=auth_headers)
    assert created.status_code == 201, created.text
    expected = {"media_upload": ["image"], "document_upload": True, "document_output": False}
    assert created.json()["files"] == expected
    fetched = await client.get(f"{base}/{created.json()['id']}", headers=auth_headers)
    assert fetched.json()["files"] == expected
    assert (await _row(db_session, created.json()["id"])).files == expected


async def test_all_off_is_stored_as_null(
    client, db_session, test_workspace, auth_headers, profile
):
    off = {"media_upload": [], "document_upload": False, "document_output": False}
    created = await client.post(
        url(test_workspace.id), json=payload(profile.id, files=off), headers=auth_headers
    )
    assert created.status_code == 201, created.text
    assert created.json()["files"] is None
    assert (await _row(db_session, created.json()["id"])).files is None


async def test_update_replaces_and_null_clears(
    client, test_workspace, auth_headers, profile
):
    base = url(test_workspace.id)
    created = await client.post(
        base, json=payload(profile.id, files={"document_output": True}), headers=auth_headers
    )
    target = f"{base}/{created.json()['id']}"

    replaced = await client.put(
        target, json=payload(profile.id, files={"document_upload": True}), headers=auth_headers
    )
    assert replaced.json()["files"] == {
        "media_upload": [], "document_upload": True, "document_output": False,
    }
    cleared = await client.put(
        target, json=payload(profile.id, files=None), headers=auth_headers
    )
    assert cleared.json()["files"] is None

    await client.put(
        target, json=payload(profile.id, files={"document_output": True}), headers=auth_headers
    )
    omitted = await client.put(target, json=payload(profile.id), headers=auth_headers)
    assert omitted.json()["files"] is None


async def test_invalid_files_answer_422_with_the_field(
    client, test_workspace, auth_headers, profile
):
    response = await client.post(
        url(test_workspace.id),
        json=payload(profile.id, files={"media_upload": ["audio"]}),
        headers=auth_headers,
    )
    assert response.status_code == 422
    detail = response.json()["detail"][0]
    assert detail["loc"] == ["body", "files.media_upload"]
    assert detail["msg"] == "accepts only image"


async def test_text_only_model_saves_with_image_on(
    client, test_workspace, auth_headers, profile
):
    response = await client.post(
        url(test_workspace.id),
        json=payload(profile.id, files={"media_upload": ["image"]}),
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["capabilities"]["input_modalities"] == ["text"]
    assert body["files"]["media_upload"] == ["image"]


async def test_non_object_files_is_rejected_by_request_parsing(
    client, test_workspace, auth_headers, profile
):
    response = await client.post(
        url(test_workspace.id), json=payload(profile.id, files="yes"), headers=auth_headers
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "files"


async def test_viewer_reads_files_but_cannot_write(
    client, db_session, test_workspace, auth_headers, viewer_headers, profile
):
    base = url(test_workspace.id)
    created = await client.post(
        base, json=payload(profile.id, files={"document_upload": True}), headers=auth_headers
    )
    fetched = await client.get(f"{base}/{created.json()['id']}", headers=viewer_headers)
    assert fetched.status_code == 200
    assert fetched.json()["files"]["document_upload"] is True
    denied = await client.post(
        base, json=payload(profile.id, name="Other", files={"document_upload": True}),
        headers=viewer_headers,
    )
    assert denied.status_code == 403


async def _stored(client, db_session, test_workspace, auth_headers, profile, value):
    base = url(test_workspace.id)
    created = await client.post(base, json=payload(profile.id), headers=auth_headers)
    agent = await db_session.get(Agent, created.json()["id"])
    agent.files = value
    await db_session.commit()
    return base, created.json()["id"]


async def test_malformed_stored_value_reads_as_null_not_500(
    client, db_session, test_workspace, auth_headers, profile
):
    base, agent_id = await _stored(client, db_session, test_workspace, auth_headers, profile, "yes")
    fetched = await client.get(f"{base}/{agent_id}", headers=auth_headers)
    assert fetched.status_code == 200
    assert fetched.json()["files"] is None
    assert (await client.get(base, headers=auth_headers)).status_code == 200


async def test_partly_malformed_stored_value_reads_as_the_resolvers_view(
    client, db_session, test_workspace, auth_headers, profile
):
    base, agent_id = await _stored(
        client, db_session, test_workspace, auth_headers, profile,
        {"document_upload": True, "media_upload": "image"},
    )
    fetched = await client.get(f"{base}/{agent_id}", headers=auth_headers)
    assert fetched.status_code == 200
    assert fetched.json()["files"] == {
        "media_upload": [], "document_upload": True, "document_output": False,
    }
