"""Chat upload route and session delete (file store spec R13)."""

import pytest
from sqlalchemy import select

from app.models.agent import Agent
from app.models.chat import ChatMessage, ChatSession
from app.models.chat_file import ChatFile
from app.models.workspace import Workspace
from app.services.api_keys import create_key
from app.utils.errors import BadRequestException
from unit_tests.factories import build_model
from unit_tests.image_samples import real_png
from unit_tests.file_samples import (
    exe_bytes,
    minimal_docx,
    pdf_bytes,
    png_bytes,
)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


DOCUMENT_UPLOAD_ON = {"document_upload": True, "document_output": False, "media_upload": []}


async def _agent(db, workspace_id, name="Helper", files=DOCUMENT_UPLOAD_ON):
    agent = Agent(
        workspace_id=workspace_id, name=name, llm_profile_id=None, system_prompt="", params={},
        files=files,
    )
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return agent


async def _session(db, workspace_id, agent_id, api_key_id=None):
    row = ChatSession(workspace_id=workspace_id, agent_id=agent_id, api_key_id=api_key_id)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@pytest.fixture
def base(test_workspace):
    return f"/api/workspaces/{test_workspace.id}/playground"


@pytest.fixture
async def chat_session(db_session, test_workspace):
    agent = await _agent(db_session, test_workspace.id)
    return await _session(db_session, test_workspace.id, agent.id)


@pytest.fixture
def upload(client, auth_headers, base):
    async def go(session_id, filename, data, content_type="application/octet-stream", headers=None, extra=None):
        return await client.post(
            f"{base}/sessions/{session_id}/files",
            files={"file": (filename, data, content_type)},
            data=extra or {},
            headers=headers or auth_headers,
        )

    return go


async def _rows(session_factory):
    async with session_factory() as db:
        return list((await db.execute(select(ChatFile))).scalars())


async def test_upload_stores_a_document_and_returns_201(
    upload, chat_session, test_workspace, session_factory, memory_storage
):
    res = await upload(chat_session.id, "plan.docx", minimal_docx(), DOCX)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["origin"] == "chat_upload"
    assert body["category"] == "document"
    assert body["status"] == "active"
    assert body["previewable"] is None
    (row,) = await _rows(session_factory)
    assert row.session_id == chat_session.id
    assert row.message_id is None
    assert row.storage_key == f"chat-uploads/{test_workspace.id}/{body['id']}"
    assert row.storage_key in memory_storage.objects


async def test_the_stored_type_follows_the_content_not_the_filename_or_declared_type(upload, chat_session):
    res = await upload(chat_session.id, "x.txt", pdf_bytes(), "text/plain")
    assert res.status_code == 201, res.text
    assert res.json()["mime_type"] == "application/pdf"
    res = await upload(chat_session.id, "a.csv", b"a,b\n1,2\n", "application/octet-stream")
    assert res.status_code == 201, res.text
    assert res.json()["mime_type"] == "text/csv"


async def test_session_in_another_workspace_or_unknown_is_404_and_nothing_is_stored(
    upload, db_session, test_user, session_factory, memory_storage
):
    other = Workspace(name="Other", owner_id=test_user.id)
    db_session.add(other)
    await db_session.commit()
    agent = await _agent(db_session, other.id)
    theirs = await _session(db_session, other.id, agent.id)
    for sid in (theirs.id, "does-not-exist"):
        res = await upload(sid, "plan.docx", minimal_docx(), DOCX)
        assert res.status_code == 404
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}


async def test_session_created_by_a_v1_key_is_404_and_stores_nothing(
    upload, db_session, test_workspace, test_user, session_factory, memory_storage
):
    agent = await _agent(db_session, test_workspace.id)
    key, _ = await create_key(db_session, workspace_id=test_workspace.id, user_id=test_user.id, name="K")
    v1_session = await _session(db_session, test_workspace.id, agent.id, api_key_id=key.id)
    res = await upload(v1_session.id, "plan.docx", minimal_docx(), DOCX)
    unknown = await upload("does-not-exist", "plan.docx", minimal_docx(), DOCX)
    assert res.status_code == 404
    assert res.json() == unknown.json()
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}


async def test_agent_and_model_come_from_the_session_not_the_body(
    upload, db_session, test_workspace, chat_session, monkeypatch
):
    other_agent = await _agent(db_session, test_workspace.id, "Other")
    seen = {}

    def spy(agent, profile, category):
        seen["agent"] = agent.id

    monkeypatch.setattr("app.services.chat_files.check_upload_allowed", spy)
    res = await upload(chat_session.id, "plan.docx", minimal_docx(), DOCX, extra={"agent_id": other_agent.id})
    assert res.status_code == 201
    assert seen["agent"] == chat_session.agent_id


async def test_the_seam_can_refuse_before_anything_is_stored(
    upload, chat_session, monkeypatch, session_factory, memory_storage
):
    def refuse(agent, profile, category):
        raise BadRequestException("media_upload_off")

    monkeypatch.setattr("app.services.chat_files.check_upload_allowed", refuse)
    res = await upload(chat_session.id, "plan.docx", minimal_docx(), DOCX)
    assert res.status_code == 400
    assert "media_upload_off" in res.text
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}


async def test_image_upload_with_switch_and_model_is_accepted(
    upload, db_session, test_workspace, memory_storage
):
    profile = build_model(test_workspace.id, name="vision", input_modalities=["text", "image"])
    db_session.add(profile)
    await db_session.flush()
    agent = Agent(
        workspace_id=test_workspace.id, name="Imager", llm_profile_id=profile.id, system_prompt="",
        params={}, files={"document_upload": True, "document_output": False, "media_upload": ["image"]},
    )
    db_session.add(agent)
    await db_session.commit()
    chat = await _session(db_session, test_workspace.id, agent.id)
    res = await upload(chat.id, "a.png", real_png(), "image/png")
    assert res.status_code == 201, res.text
    assert res.json()["category"] == "image"


async def test_upload_route_answers_the_codes(upload, db_session, test_workspace):
    off = await _agent(db_session, test_workspace.id, "Off", files=None)
    off_session = await _session(db_session, test_workspace.id, off.id)
    res = await upload(off_session.id, "plan.docx", minimal_docx(), DOCX)
    assert res.status_code == 400
    assert res.json() == {"detail": "document_upload_off"}

    docs = await _agent(db_session, test_workspace.id, "Docs")
    docs_session = await _session(db_session, test_workspace.id, docs.id)
    res = await upload(docs_session.id, "a.png", png_bytes(), "image/png")
    assert res.status_code == 400
    assert res.json() == {"detail": "media_upload_off"}
    res = await upload(docs_session.id, "plan.docx", minimal_docx(), DOCX)
    assert res.status_code == 201

    imager = await _agent(
        db_session, test_workspace.id, "Imager2", files={"media_upload": ["image"]}
    )
    imager_session = await _session(db_session, test_workspace.id, imager.id)
    res = await upload(imager_session.id, "a.png", png_bytes(), "image/png")
    assert res.status_code == 400
    assert res.json() == {"detail": "media_type_not_supported"}


async def test_v1_session_upload_is_404_before_the_seam(
    upload, db_session, test_workspace, test_user
):
    agent = await _agent(db_session, test_workspace.id, "V1", files=None)
    key, _ = await create_key(
        db_session, workspace_id=test_workspace.id, user_id=test_user.id, name="K2"
    )
    v1_session = await _session(db_session, test_workspace.id, agent.id, api_key_id=key.id)
    res = await upload(v1_session.id, "plan.docx", minimal_docx(), DOCX)
    assert res.status_code == 404


async def test_json_upload_is_refused_400_type_not_allowed(upload, chat_session):
    res = await upload(chat_session.id, "a.json", b'{"a": 1}', "application/json")
    assert res.status_code == 400
    assert "type_not_allowed" in res.text


async def test_html_text_is_stored_as_text_plain(upload, chat_session, client, auth_headers, base):
    res = await upload(chat_session.id, "a.html", b"<html><script>alert(1)</script></html>", "text/html")
    assert res.status_code == 201, res.text
    assert res.json()["mime_type"] == "text/plain"
    download = await client.get(
        f"/api/workspaces/{chat_session.workspace_id}/chat-files/{res.json()['id']}/download",
        headers=auth_headers,
    )
    assert download.status_code == 200
    assert download.headers["x-content-type-options"] == "nosniff"


async def test_the_declared_type_is_ignored_for_a_text_file(upload, chat_session):
    res = await upload(chat_session.id, "notes.txt", b"hello", "application/json")
    assert res.status_code == 201, res.text
    assert res.json()["mime_type"] == "text/plain"


async def test_a_renamed_executable_is_400_type_mismatch(upload, chat_session):
    res = await upload(chat_session.id, "a.png", exe_bytes(), "image/png")
    assert res.status_code == 400
    assert "type_mismatch" in res.text


async def test_latin1_csv_passes_the_library_route_and_fails_the_chat_route(
    client, auth_headers, test_workspace, upload, chat_session
):
    data = "name,city\nJosé,Zürich\n".encode("latin-1")
    lib = await client.post(
        f"/api/workspaces/{test_workspace.id}/files/documents",
        files={"file": ("a.csv", data, "text/csv")},
        headers=auth_headers,
    )
    assert lib.status_code == 201, lib.text
    chat = await upload(chat_session.id, "a.csv", data, "text/csv")
    assert chat.status_code == 400
    assert "invalid_file: not_utf8" in chat.text


@pytest.mark.parametrize(
    "cap,filename,data,ctype",
    [
        ("CHAT_DOCUMENT_MAX_BYTES_OOXML", "a.docx", minimal_docx() + b"x" * 400, DOCX),
        ("CHAT_DOCUMENT_MAX_BYTES_PDF", "a.pdf", pdf_bytes() + b"x" * 400, "application/pdf"),
        ("CHAT_DOCUMENT_MAX_BYTES_TEXT", "a.csv", b"a,b\n" + b"1,2\n" * 200, "text/csv"),
    ],
    ids=["ooxml", "pdf", "text"],
)
async def test_per_type_caps_answer_400_file_too_large(
    upload, chat_session, monkeypatch, cap, filename, data, ctype
):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), cap, 100)
    res = await upload(chat_session.id, filename, data, ctype)
    assert res.status_code == 400
    assert "file_too_large" in res.text


async def test_a_body_over_the_overall_ceiling_is_400_file_too_large(
    upload, chat_session, monkeypatch, session_factory
):
    monkeypatch.setattr("app.routers.playground.chat_upload_ceiling", lambda: 100)
    res = await upload(chat_session.id, "a.csv", b"a,b\n" + b"1,2\n" * 200, "text/csv")
    assert res.status_code == 400
    assert "file_too_large" in res.text
    assert await _rows(session_factory) == []


async def test_an_empty_file_is_400(upload, chat_session):
    res = await upload(chat_session.id, "a.csv", b"", "text/csv")
    assert res.status_code == 400


async def test_a_storage_write_failure_is_500_and_no_row(
    upload, chat_session, memory_storage, session_factory, monkeypatch
):
    from app.services.storage.base import StorageError

    async def boom(*a, **k):
        raise StorageError("down")

    monkeypatch.setattr(memory_storage, "upload_file", boom)
    res = await upload(chat_session.id, "plan.docx", minimal_docx(), DOCX)
    assert res.status_code == 500
    assert await _rows(session_factory) == []


async def test_a_viewer_cannot_upload(upload, chat_session, viewer_headers):
    res = await upload(chat_session.id, "plan.docx", minimal_docx(), DOCX, headers=viewer_headers)
    assert res.status_code == 403


async def test_deleting_a_session_marks_its_chat_files_and_they_answer_410(
    client, auth_headers, base, upload, chat_session, session_factory, memory_storage, test_workspace
):
    first = (await upload(chat_session.id, "a.docx", minimal_docx(), DOCX)).json()
    second = (await upload(chat_session.id, "b.csv", b"a,b\n1,2\n", "text/csv")).json()
    async with session_factory() as db:
        message = ChatMessage(session_id=chat_session.id, role="user", content="hi")
        db.add(message)
        await db.flush()
        row = (await db.execute(select(ChatFile).where(ChatFile.id == second["id"]))).scalar_one()
        row.message_id = message.id
        await db.commit()
    keys = [r.storage_key for r in await _rows(session_factory)]
    assert all(k in memory_storage.objects for k in keys)

    res = await client.delete(f"{base}/sessions/{chat_session.id}", headers=auth_headers)
    assert res.status_code == 200

    rows = await _rows(session_factory)
    assert len(rows) == 2
    for row in rows:
        assert row.deleted_at is not None
        assert row.session_id is None
    for body in (first, second):
        download = await client.get(
            f"/api/workspaces/{test_workspace.id}/chat-files/{body['id']}/download", headers=auth_headers
        )
        assert download.status_code == 410
    assert all(k not in memory_storage.objects for k in keys)


async def test_deleting_a_session_leaves_files_of_other_sessions_untouched(
    client, auth_headers, base, upload, chat_session, db_session, test_workspace, session_factory, memory_storage
):
    other = await _session(db_session, test_workspace.id, chat_session.agent_id)
    kept = (await upload(other.id, "a.docx", minimal_docx(), DOCX)).json()
    await upload(chat_session.id, "b.docx", minimal_docx(), DOCX)
    res = await client.delete(f"{base}/sessions/{chat_session.id}", headers=auth_headers)
    assert res.status_code == 200
    rows = {r.id: r for r in await _rows(session_factory)}
    assert rows[kept["id"]].deleted_at is None
    assert rows[kept["id"]].session_id == other.id
    assert rows[kept["id"]].storage_key in memory_storage.objects
