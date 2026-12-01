"""Library deletes purge every version through `storage_purges` (file store spec R17)."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

from sqlalchemy import select

from app.models.agent import Agent, AgentDocument
from app.models.chat_file import ChatFile
from app.models.knowledge import Document
from app.models.storage_purge import StoragePurge
from app.services.file_sweeper import run_sweep
from app.services.storage import build_storage_key


def _url(workspace_id, path=""):
    return f"/api/workspaces/{workspace_id}/files{path}"


async def upload(client, headers, workspace_id, name="notes.txt", body=b"hello library"):
    response = await client.post(
        _url(workspace_id, "/documents"),
        files={"file": (name, body, "text/plain")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def delete(client, headers, workspace_id, document_id):
    return await client.delete(
        _url(workspace_id, f"/documents/{document_id}"), headers=headers
    )


async def purge_rows(session_factory):
    async with session_factory() as db:
        return list((await db.execute(select(StoragePurge))).scalars())


async def test_delete_document_removes_the_row_and_writes_a_purge_row_in_one_transaction(
    client, auth_headers, test_workspace, session_factory, monkeypatch
):
    monkeypatch.setattr("app.routers.files.purge_in_background", AsyncMock())
    document = await upload(client, auth_headers, test_workspace.id)
    key = build_storage_key(test_workspace.id, document["id"])

    response = await delete(client, auth_headers, test_workspace.id, document["id"])

    assert response.status_code == 200, response.text
    async with session_factory() as db:
        assert await db.get(Document, document["id"]) is None
    rows = await purge_rows(session_factory)
    assert [(r.storage_key, r.purged_at) for r in rows] == [(key, None)]


async def test_delete_document_purges_all_versions_in_the_background(
    client, auth_headers, test_workspace, session_factory, memory_storage
):
    document = await upload(client, auth_headers, test_workspace.id)
    key = build_storage_key(test_workspace.id, document["id"])

    response = await delete(client, auth_headers, test_workspace.id, document["id"])

    assert response.status_code == 200, response.text
    assert ("delete_all_versions", key) in memory_storage.calls
    assert key not in memory_storage.objects
    rows = await purge_rows(session_factory)
    assert len(rows) == 1 and rows[0].purged_at is not None


async def test_a_failed_purge_leaves_the_purge_row_pending_and_the_next_sweep_purges_it(
    client, auth_headers, test_workspace, session_factory, memory_storage
):
    document = await upload(client, auth_headers, test_workspace.id)
    memory_storage.fail_delete_all_versions = 1

    response = await delete(client, auth_headers, test_workspace.id, document["id"])

    assert response.status_code == 200, response.text
    rows = await purge_rows(session_factory)
    assert rows[0].purged_at is None and rows[0].purge_attempts == 1

    async with session_factory() as db:
        await run_sweep(db, memory_storage, datetime.now(timezone.utc), 10)
    rows = await purge_rows(session_factory)
    assert rows[0].purged_at is not None


async def test_an_attached_document_still_answers_409_and_writes_no_purge_row(
    client, auth_headers, test_workspace, session_factory, db_session
):
    document = await upload(client, auth_headers, test_workspace.id)
    agent = Agent(workspace_id=test_workspace.id, name="Reader", system_prompt="x", params={})
    db_session.add(agent)
    await db_session.commit()
    db_session.add(AgentDocument(agent_id=agent.id, document_id=document["id"]))
    await db_session.commit()

    response = await delete(client, auth_headers, test_workspace.id, document["id"])

    assert response.status_code == 409, response.text
    assert await purge_rows(session_factory) == []


async def test_a_viewer_cannot_delete_a_document(
    client, auth_headers, viewer_headers, test_workspace, session_factory
):
    document = await upload(client, auth_headers, test_workspace.id)

    response = await delete(client, viewer_headers, test_workspace.id, document["id"])

    assert response.status_code == 403, response.text
    async with session_factory() as db:
        assert await db.get(Document, document["id"]) is not None
    assert await purge_rows(session_factory) == []


async def test_delete_document_without_a_file_url_writes_no_purge_row(
    client, auth_headers, test_workspace, session_factory
):
    async with session_factory() as db:
        row = Document(
            workspace_id=test_workspace.id,
            filename="legacy.txt",
            mime_type="text/plain",
            file_size=1,
            content="x",
            status="stored",
        )
        db.add(row)
        await db.commit()
        document_id = row.id

    response = await delete(client, auth_headers, test_workspace.id, document_id)

    assert response.status_code == 200, response.text
    assert await purge_rows(session_factory) == []


async def test_deleting_a_library_file_does_not_touch_chat_files(
    client, auth_headers, test_workspace, session_factory
):
    async with session_factory() as db:
        chat_file = ChatFile(
            workspace_id=test_workspace.id,
            origin="chat_upload",
            category="document",
            filename="a.csv",
            mime_type="text/csv",
            size=3,
            sha256="0" * 64,
            storage_key=f"chat-uploads/{test_workspace.id}/f1",
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        )
        db.add(chat_file)
        await db.commit()
        chat_id = chat_file.id
    document = await upload(client, auth_headers, test_workspace.id)

    await delete(client, auth_headers, test_workspace.id, document["id"])

    async with session_factory() as db:
        row = await db.get(ChatFile, chat_id)
        assert row.purge_pending is False and row.purged_at is None


async def _workspace_with_two_files(client, auth_headers, workspace_id):
    first = await upload(client, auth_headers, workspace_id, name="a.txt")
    second = await upload(client, auth_headers, workspace_id, name="b.txt", body=b"second")
    return [build_storage_key(workspace_id, d["id"]) for d in (first, second)]


async def test_workspace_delete_writes_purge_rows_and_purges_every_version(
    client, auth_headers, test_workspace, session_factory, memory_storage, monkeypatch
):
    monkeypatch.setattr("app.routers.workspaces.get_storage", lambda: memory_storage)
    keys = await _workspace_with_two_files(client, auth_headers, test_workspace.id)

    response = await client.delete(f"/api/workspaces/{test_workspace.id}", headers=auth_headers)

    assert response.status_code == 200, response.text
    for key in keys:
        assert ("delete_all_versions", key) in memory_storage.calls
        assert key not in memory_storage.objects
    rows = await purge_rows(session_factory)
    assert sorted(r.storage_key for r in rows) == sorted(keys)
    assert all(r.purged_at is not None for r in rows)


async def test_workspace_delete_with_a_failed_purge_leaves_it_pending_until_a_sweep(
    client, auth_headers, test_workspace, session_factory, memory_storage, monkeypatch
):
    monkeypatch.setattr("app.routers.workspaces.get_storage", lambda: memory_storage)
    keys = await _workspace_with_two_files(client, auth_headers, test_workspace.id)
    memory_storage.fail_delete_all_versions = 1

    response = await client.delete(f"/api/workspaces/{test_workspace.id}", headers=auth_headers)

    assert response.status_code == 200, response.text
    rows = await purge_rows(session_factory)
    assert len(rows) == len(keys)
    assert any(r.purged_at is None for r in rows)

    async with session_factory() as db:
        await run_sweep(db, memory_storage, datetime.now(timezone.utc), 10)
    assert all(r.purged_at is not None for r in await purge_rows(session_factory))


async def _folder_with_documents(client, headers, workspace_id, names):
    created = await client.post(
        _url(workspace_id, "/folders"), json={"name": "Handbook"}, headers=headers
    )
    folder_id = created.json()["id"]
    keys = []
    for name in names:
        response = await client.post(
            _url(workspace_id, "/documents"),
            files={"file": (name, b"hello", "text/plain")},
            data={"folder_id": folder_id},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        keys.append(build_storage_key(workspace_id, response.json()["id"]))
    return folder_id, keys


async def _force_delete(client, headers, workspace_id, folder_id):
    return await client.request(
        "DELETE",
        _url(workspace_id, f"/folders/{folder_id}?force=true"),
        json={"confirm_name": "Handbook"},
        headers=headers,
    )


async def test_folder_delete_queues_one_purge_per_document_and_never_hides_only(
    client, auth_headers, test_workspace, session_factory, memory_storage, monkeypatch
):
    monkeypatch.setattr("app.routers.files.purge_in_background", AsyncMock())
    folder_id, keys = await _folder_with_documents(
        client, auth_headers, test_workspace.id, ["a.txt", "b.txt"]
    )
    memory_storage.calls.clear()

    response = await _force_delete(client, auth_headers, test_workspace.id, folder_id)

    assert response.status_code == 200, response.text
    rows = await purge_rows(session_factory)
    assert sorted((r.storage_key, r.purged_at) for r in rows) == sorted((k, None) for k in keys)
    assert not [c for c in memory_storage.calls if c[0] == "delete_file"]


async def test_folder_delete_purges_all_versions_in_the_background(
    client, auth_headers, test_workspace, session_factory, memory_storage
):
    folder_id, keys = await _folder_with_documents(
        client, auth_headers, test_workspace.id, ["a.txt"]
    )

    response = await _force_delete(client, auth_headers, test_workspace.id, folder_id)

    assert response.status_code == 200, response.text
    assert ("delete_all_versions", keys[0]) in memory_storage.calls
    assert keys[0] not in memory_storage.objects
