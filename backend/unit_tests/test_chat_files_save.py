"""Save a chat file to the library by server-side copy (file store spec R14)."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.chat_file import ChatFile
from app.models.knowledge import Document, FileFolder
from app.models.workspace import Workspace
from app.services import chat_files
from app.services.file_sweeper import run_sweep
from app.utils.errors import BadRequestException
from unit_tests.file_samples import (
    gif_bytes,
    jpeg_bytes,
    minimal_pptx,
    png_bytes,
    webp_bytes,
)

FUTURE = timedelta(days=30)
PAST = timedelta(days=-1)


@pytest.fixture
def storage(memory_storage):
    return memory_storage


@pytest.fixture
def base(test_workspace):
    return f"/api/workspaces/{test_workspace.id}/chat-files"


@pytest.fixture
def make_file(session_factory, test_workspace, storage):
    counter = {"n": 0}

    async def make(*, data=b"a,b\n1,2\n", filename="b.csv", mime="text/csv", expires=FUTURE, **kw):
        counter["n"] += 1
        values = dict(
            workspace_id=test_workspace.id,
            origin="chat_upload",
            category="document",
            filename=filename,
            mime_type=mime,
            size=len(data),
            sha256="0" * 64,
            storage_key=f"chat-uploads/{test_workspace.id}/f{counter['n']}",
            expires_at=datetime.now(timezone.utc) + expires,
        )
        values.update(kw)
        async with session_factory() as db:
            row = ChatFile(**values)
            db.add(row)
            await db.commit()
            await db.refresh(row)
        storage.objects[row.storage_key] = data
        return row

    return make


@pytest.fixture
def make_folder(session_factory, test_workspace):
    async def make(name="Reports"):
        async with session_factory() as db:
            folder = FileFolder(workspace_id=test_workspace.id, name=name)
            db.add(folder)
            await db.commit()
            await db.refresh(folder)
            return folder

    return make


@pytest.fixture
def make_document(session_factory, test_workspace):
    async def make(filename, folder_id=None):
        async with session_factory() as db:
            doc = Document(
                workspace_id=test_workspace.id,
                folder_id=folder_id,
                filename=filename,
                file_url=f"workspaces/{test_workspace.id}/files/existing-{filename}",
                file_size=1,
                mime_type="text/csv",
                status="stored",
                metadata_={},
            )
            db.add(doc)
            await db.commit()
            await db.refresh(doc)
            return doc

    return make


async def documents(session_factory, workspace_id):
    async with session_factory() as db:
        return list(
            (await db.execute(select(Document).where(Document.workspace_id == workspace_id)))
            .scalars()
            .all()
        )


def copies(storage):
    return [c for c in storage.calls if c[0] == "copy_file"]


async def test_save_copies_server_side_and_creates_a_stored_document(
    client, auth_headers, base, make_file, storage, session_factory, test_workspace, test_user
):
    row = await make_file(data=b"a,b\n1,2\n")
    res = await client.post(f"{base}/{row.id}/save-to-library", json={}, headers=auth_headers)
    assert res.status_code == 201, res.text
    body = res.json()
    doc = (await documents(session_factory, test_workspace.id))[0]
    key = f"workspaces/{test_workspace.id}/files/{doc.id}"
    assert ("copy_file", row.storage_key, key) in storage.calls
    assert not any(c[0] == "download_file" for c in storage.calls)
    assert storage.objects[key] == b"a,b\n1,2\n"
    assert doc.status == "stored"
    assert doc.mime_type == "text/csv"
    assert doc.file_size == row.size
    assert doc.file_url == key
    assert doc.metadata_["saved_from_chat_file"] == row.id
    assert doc.metadata_["uploaded_by"] == test_user.id
    assert body == {
        "id": doc.id,
        "filename": "b.csv",
        "file_size": row.size,
        "mime_type": "text/csv",
        "folder_id": None,
        "attached_agent_count": 0,
        "created_at": body["created_at"],
    }


async def test_save_uses_the_given_folder_and_name(
    client, auth_headers, base, make_file, make_folder, session_factory, test_workspace
):
    folder = await make_folder()
    row = await make_file()
    res = await client.post(
        f"{base}/{row.id}/save-to-library",
        json={"folder_id": folder.id, "name": "  ../q3/summary.csv "},
        headers=auth_headers,
    )
    assert res.status_code == 201
    assert res.json()["filename"] == "summary.csv"
    assert res.json()["folder_id"] == folder.id
    doc = (await documents(session_factory, test_workspace.id))[0]
    assert doc.folder_id == folder.id


async def test_save_name_collision_in_the_same_folder_is_409_and_nothing_is_copied(
    client, auth_headers, base, make_file, make_folder, make_document, storage
):
    folder = await make_folder()
    other = await make_folder("Other")
    await make_document("B.CSV", folder.id)
    row = await make_file()
    res = await client.post(
        f"{base}/{row.id}/save-to-library", json={"folder_id": folder.id}, headers=auth_headers
    )
    assert res.status_code == 409
    assert "name_taken" in res.text
    assert copies(storage) == []
    # Another folder or unfiled does not collide.
    assert (
        await client.post(
            f"{base}/{row.id}/save-to-library", json={"folder_id": other.id}, headers=auth_headers
        )
    ).status_code == 201
    assert (
        await client.post(f"{base}/{row.id}/save-to-library", json={}, headers=auth_headers)
    ).status_code == 201


async def test_save_collision_is_checked_against_the_sanitised_name(
    client, auth_headers, base, make_file, make_folder, make_document, storage
):
    folder = await make_folder()
    await make_document("b.csv", folder.id)
    row = await make_file()
    res = await client.post(
        f"{base}/{row.id}/save-to-library",
        json={"folder_id": folder.id, "name": "x/b.csv"},
        headers=auth_headers,
    )
    assert res.status_code == 409
    assert "name_taken" in res.text
    assert copies(storage) == []


async def test_save_collision_treats_underscore_and_percent_literally(
    client, auth_headers, base, make_file, make_document
):
    await make_document("reportX1.csv")
    await make_document("100%.csv")
    row = await make_file()
    for name in ("report_1.csv", "1000.csv"):
        res = await client.post(
            f"{base}/{row.id}/save-to-library", json={"name": name}, headers=auth_headers
        )
        assert res.status_code == 201, name


@pytest.mark.parametrize("name", ["   ", ""])
async def test_save_with_a_blank_name_is_400_name_required(
    client, auth_headers, base, make_file, storage, name
):
    row = await make_file()
    res = await client.post(
        f"{base}/{row.id}/save-to-library", json={"name": name}, headers=auth_headers
    )
    assert res.status_code == 400
    assert "name_required" in res.text
    assert copies(storage) == []


async def test_save_with_a_null_name_uses_the_chat_files_own_name(
    client, auth_headers, base, make_file
):
    row = await make_file(filename="mine.csv")
    res = await client.post(
        f"{base}/{row.id}/save-to-library", json={"name": None}, headers=auth_headers
    )
    assert res.status_code == 201
    assert res.json()["filename"] == "mine.csv"


async def test_save_of_a_gif_is_400_type_not_allowed_in_library(
    client, auth_headers, base, make_file, storage
):
    row = await make_file(data=gif_bytes(), filename="a.gif", mime="image/gif", category="image")
    res = await client.post(f"{base}/{row.id}/save-to-library", json={}, headers=auth_headers)
    assert res.status_code == 400
    assert "type_not_allowed_in_library" in res.text
    assert copies(storage) == []


@pytest.mark.parametrize(
    "data,filename,mime,category",
    [
        (minimal_pptx(), "a.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "document"),
        (png_bytes(), "a.png", "image/png", "image"),
        (jpeg_bytes(), "a.jpg", "image/jpeg", "image"),
        (webp_bytes(), "a.webp", "image/webp", "image"),
    ],
)
async def test_save_of_pptx_png_jpeg_and_webp_succeeds(
    client, auth_headers, base, make_file, data, filename, mime, category
):
    row = await make_file(data=data, filename=filename, mime=mime, category=category)
    res = await client.post(f"{base}/{row.id}/save-to-library", json={}, headers=auth_headers)
    assert res.status_code == 201, res.text
    assert res.json()["mime_type"] == mime


async def test_save_removes_the_copy_when_the_insert_fails(
    session_factory, make_file, storage, test_workspace, test_user, monkeypatch
):
    row = await make_file()
    async with session_factory() as db:
        file = await db.get(ChatFile, row.id)

        async def boom():
            raise RuntimeError("commit failed")

        monkeypatch.setattr(db, "commit", boom)
        with pytest.raises(RuntimeError):
            await chat_files.save_to_library(
                db, storage, file=file, folder_id=None, name=None, user_id=test_user.id
            )
    copy_call = copies(storage)[0]
    assert ("delete_all_versions", copy_call[2]) in storage.calls
    assert copy_call[2] not in storage.objects


async def test_save_with_an_unknown_folder_is_404_and_nothing_is_copied(
    client, auth_headers, base, make_file, storage
):
    row = await make_file()
    res = await client.post(
        f"{base}/{row.id}/save-to-library", json={"folder_id": "nope"}, headers=auth_headers
    )
    assert res.status_code == 404
    assert copies(storage) == []


async def test_save_over_the_library_size_gate_is_413(
    client, auth_headers, base, make_file, storage, monkeypatch
):
    row = await make_file(data=b"a,b\n1,2\n")
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "STORAGE_MAX_UPLOAD_BYTES", 3)
    res = await client.post(f"{base}/{row.id}/save-to-library", json={}, headers=auth_headers)
    assert res.status_code == 413
    assert copies(storage) == []


@pytest.mark.parametrize(
    "overrides",
    [{"expires": PAST}, {"deleted_at": datetime.now(timezone.utc)}],
)
async def test_save_from_an_expired_or_deleted_file_is_410(
    client, auth_headers, base, make_file, storage, overrides
):
    row = await make_file(**overrides)
    res = await client.post(f"{base}/{row.id}/save-to-library", json={}, headers=auth_headers)
    assert res.status_code == 410
    assert copies(storage) == []


async def test_a_viewer_cannot_save(client, viewer_headers, base, make_file):
    row = await make_file()
    res = await client.post(f"{base}/{row.id}/save-to-library", json={}, headers=viewer_headers)
    assert res.status_code == 403


async def test_the_saved_library_file_survives_the_source_purge(
    client, auth_headers, base, make_file, storage, session_factory, test_workspace
):
    row = await make_file(expires=PAST)
    # Active at save time: move the expiry into the future, save, then expire and sweep.
    async with session_factory() as db:
        file = await db.get(ChatFile, row.id)
        file.expires_at = datetime.now(timezone.utc) + FUTURE
        await db.commit()
    res = await client.post(f"{base}/{row.id}/save-to-library", json={}, headers=auth_headers)
    assert res.status_code == 201
    async with session_factory() as db:
        file = await db.get(ChatFile, row.id)
        file.expires_at = datetime.now(timezone.utc) + PAST
        await db.commit()
    async with session_factory() as db:
        await run_sweep(db, storage, datetime.now(timezone.utc), 50)
    assert row.storage_key not in storage.objects
    doc = (await documents(session_factory, test_workspace.id))[0]
    assert await storage.download_file(doc.file_url) == b"a,b\n1,2\n"
