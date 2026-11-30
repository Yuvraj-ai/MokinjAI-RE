"""Chat file service core (file store spec R8, R9, R10, R15, R16)."""

import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.agent import Agent
from app.models.chat import ChatSession
from app.models.chat_file import ChatFile
from app.services import chat_files
from app.services.chat_files import (
    category_for,
    check_upload_allowed,
    chat_upload_ceiling,
    file_status,
    max_bytes_for,
    preview_kind_for,
    safe_display_filename,
    store_chat_upload,
)
from app.services.file_sniff import DOCX, PPTX, XLSX
from app.utils.errors import AppException, BadRequestException
from unit_tests import file_samples as fs
from unit_tests.fakes_storage import MemoryStorage
from unit_tests.image_samples import real_png

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


DOCUMENT_UPLOAD_ON = {"document_upload": True, "document_output": False, "media_upload": []}


async def _session(db, workspace_id, user_id=None, name="Helper", files=DOCUMENT_UPLOAD_ON):
    agent = Agent(
        workspace_id=workspace_id, name=name, llm_profile_id=None, system_prompt="", params={},
        files=files,
    )
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    session = ChatSession(workspace_id=workspace_id, agent_id=agent.id, created_by=user_id)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return agent, session


async def make_chat_file(db, workspace_id, **overrides) -> ChatFile:
    values = dict(
        workspace_id=workspace_id,
        origin="chat_upload",
        category="document",
        filename="a.csv",
        mime_type="text/csv",
        size=3,
        sha256="0" * 64,
        storage_key="chat-uploads/x/y",
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    values.update(overrides)
    row = ChatFile(**values)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


def _row(**kw) -> ChatFile:
    values = dict(expires_at=NOW + timedelta(days=1), deleted_at=None, purged_at=None)
    values.update(kw)
    return ChatFile(**values)


@pytest.mark.parametrize(
    "mime,expected",
    [
        ("image/png", "image"),
        ("image/jpeg", "image"),
        ("image/webp", "image"),
        ("image/gif", "image"),
        (DOCX, "document"),
        (XLSX, "document"),
        (PPTX, "document"),
        ("application/pdf", "document"),
        ("text/csv", "document"),
        ("text/plain", "document"),
        ("text/markdown", "document"),
        ("application/json", "document"),
        ("application/zip", "other"),
    ],
)
def test_category_for_mime(mime, expected):
    assert category_for(mime) == expected


@pytest.mark.parametrize(
    "mime,expected",
    [
        ("image/png", "image"),
        ("image/gif", "image"),
        ("application/pdf", "pdf"),
        ("text/plain", "text"),
        ("text/markdown", "text"),
        ("application/json", "text"),
        ("text/csv", "table"),
        (XLSX, "table"),
        (DOCX, None),
        (PPTX, None),
        ("image/svg+xml", None),
        ("text/html", None),
    ],
)
def test_previewable_kind_for_mime(mime, expected):
    assert preview_kind_for(mime) == expected


def test_file_status_active_expired_deleted():
    assert file_status(_row(), NOW) == "active"
    assert file_status(_row(expires_at=NOW), NOW) == "expired"
    assert file_status(_row(expires_at=NOW - timedelta(seconds=1)), NOW) == "expired"
    assert file_status(_row(purged_at=NOW), NOW) == "expired"
    # deleted wins over expired
    assert file_status(_row(deleted_at=NOW, expires_at=NOW - timedelta(days=1)), NOW) == "deleted"


def test_safe_display_filename_strips_paths_and_controls():
    name = safe_display_filename("../../a\r\nb.txt", "fallback")
    assert "/" not in name and "\\" not in name and ".." not in name
    assert not any(ord(c) < 0x20 or ord(c) == 0x7F for c in name)
    assert safe_display_filename("  spaced.txt  ", "fb") == "spaced.txt"
    assert len(safe_display_filename("a" * 300, "fb")) == 255
    assert safe_display_filename("", "the-id") == "the-id"
    assert safe_display_filename("   ", "the-id") == "the-id"
    assert safe_display_filename(None, "the-id") == "the-id"
    assert safe_display_filename("C:\\x\\y\\z.docx", "fb") == "z.docx"


def test_max_bytes_for_each_type(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "CHAT_DOCUMENT_MAX_BYTES_OOXML", 11)
    monkeypatch.setattr(s, "CHAT_DOCUMENT_MAX_BYTES_PDF", 22)
    monkeypatch.setattr(s, "CHAT_DOCUMENT_MAX_BYTES_TEXT", 33)
    for mime in (DOCX, XLSX, PPTX):
        assert max_bytes_for(mime) == 11
    assert max_bytes_for("application/pdf") == 22
    for mime in ("text/csv", "text/plain", "text/markdown", "application/json"):
        assert max_bytes_for(mime) == 33
    assert chat_upload_ceiling() == 33


def test_check_upload_allowed_allows_a_document_with_the_switch_on():
    agent = SimpleNamespace(files={"document_upload": True})
    assert check_upload_allowed(agent, object(), "document") is None


@pytest.mark.asyncio
async def test_store_chat_upload_writes_bytes_then_inserts_the_row(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id)
    storage = MemoryStorage()
    data = fs.minimal_docx()
    row = await store_chat_upload(
        db_session, storage, session=session, agent=agent, profile=None,
        user_id=test_user.id, filename="../r.docx", data=data,
    )
    assert storage.objects[f"chat-uploads/{test_workspace.id}/{row.id}"] == data
    assert row.origin == "chat_upload"
    assert row.message_id is None
    assert row.session_id == session.id
    assert row.created_by == test_user.id
    assert row.filename == "r.docx"
    assert row.mime_type == DOCX
    assert row.category == "document"
    assert row.size == len(data)
    assert row.sha256 == hashlib.sha256(data).hexdigest()
    assert abs((row.expires_at - row.created_at) - timedelta(days=30)) < timedelta(seconds=5)


@pytest.mark.asyncio
async def test_store_chat_upload_image_is_stored_with_a_model_copy(db_session, test_workspace, test_user):
    agent, session = await _session(
        db_session, test_workspace.id, files={"media_upload": ["image"]}
    )
    profile = SimpleNamespace(input_modalities=["text", "image"])
    storage = MemoryStorage()
    data = real_png()
    row = await store_chat_upload(
        db_session, storage, session=session, agent=agent, profile=profile,
        user_id=test_user.id, filename="a.png", data=data,
    )
    assert row.category == "image"
    assert storage.objects[row.storage_key] == data
    assert row.model_storage_key in storage.objects
    assert (row.width, row.height) == (64, 48)


@pytest.mark.asyncio
async def test_store_chat_upload_checks_the_seam_before_storing(db_session, test_workspace, test_user, monkeypatch):
    agent, session = await _session(db_session, test_workspace.id)
    seen = []

    def seam(a, p, category):
        seen.append((a, p, category))
        raise BadRequestException("media_upload_off")

    monkeypatch.setattr(chat_files, "check_upload_allowed", seam)
    storage = MemoryStorage()
    profile = object()
    with pytest.raises(BadRequestException) as exc:
        await store_chat_upload(
            db_session, storage, session=session, agent=agent, profile=profile,
            user_id=test_user.id, filename="a.docx", data=fs.minimal_docx(),
        )
    assert exc.value.detail == "media_upload_off"
    assert storage.objects == {}
    assert seen == [(agent, profile, "document")]


@pytest.mark.asyncio
async def test_store_chat_upload_enforces_the_per_type_cap(db_session, test_workspace, test_user, monkeypatch):
    agent, session = await _session(db_session, test_workspace.id)
    monkeypatch.setattr(get_settings(), "CHAT_DOCUMENT_MAX_BYTES_TEXT", 10)
    storage = MemoryStorage()
    with pytest.raises(BadRequestException) as exc:
        await store_chat_upload(
            db_session, storage, session=session, agent=agent, profile=None,
            user_id=test_user.id, filename="a.csv", data=b"a,b\n" * 10,
        )
    assert exc.value.detail == "file_too_large"
    assert storage.objects == {}


@pytest.mark.asyncio
async def test_store_chat_upload_rejects_an_empty_file(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id)
    with pytest.raises(BadRequestException) as exc:
        await store_chat_upload(
            db_session, MemoryStorage(), session=session, agent=agent, profile=None,
            user_id=test_user.id, filename="a.csv", data=b"",
        )
    assert exc.value.detail == "The uploaded file is empty"


@pytest.mark.asyncio
async def test_store_chat_upload_runs_the_strict_rules(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id)
    storage = MemoryStorage()
    with pytest.raises(BadRequestException) as exc:
        await store_chat_upload(
            db_session, storage, session=session, agent=agent, profile=None,
            user_id=test_user.id, filename="a.csv", data="caf\xe9,1\n".encode("latin-1"),
        )
    assert exc.value.detail == "invalid_file: not_utf8"
    assert storage.objects == {}


@pytest.mark.asyncio
async def test_store_chat_upload_removes_the_object_when_the_insert_fails(
    db_session, test_workspace, test_user, monkeypatch
):
    agent, session = await _session(db_session, test_workspace.id)
    workspace_id = test_workspace.id  # the rollback expires loaded rows
    storage = MemoryStorage()

    async def boom():
        raise RuntimeError("commit failed")

    monkeypatch.setattr(db_session, "commit", boom)
    with pytest.raises(RuntimeError):
        await store_chat_upload(
            db_session, storage, session=session, agent=agent, profile=None,
            user_id=test_user.id, filename="a.docx", data=fs.minimal_docx(),
        )
    deletes = [c for c in storage.calls if c[0] == "delete_all_versions"]
    assert len(deletes) == 1
    assert deletes[0][1].startswith(f"chat-uploads/{workspace_id}/")
    assert storage.objects == {}


@pytest.mark.asyncio
async def test_store_chat_upload_storage_failure_is_a_500_and_no_row(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id)
    storage = MemoryStorage()
    storage.fail_all_uploads = True
    with pytest.raises(AppException) as exc:
        await store_chat_upload(
            db_session, storage, session=session, agent=agent, profile=None,
            user_id=test_user.id, filename="a.docx", data=fs.minimal_docx(),
        )
    assert exc.value.status_code == 500
    assert (await db_session.execute(select(ChatFile))).scalars().all() == []


@pytest.mark.asyncio
async def test_html_text_is_stored_as_text_plain_through_an_upload(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id)
    row = await store_chat_upload(
        db_session, MemoryStorage(), session=session, agent=agent, profile=None,
        user_id=test_user.id, filename="a.html", data=b"<html><body>x</body></html>",
    )
    assert row.mime_type == "text/plain"


# ---- persist_generated_files and delivered_payload (R15) ----


async def _persist(db, storage, ws_id, session_id, user_id, files, **kw):
    return await chat_files.persist_generated_files(
        db, storage, workspace_id=ws_id, session_id=session_id, message_id=None,
        execution_id=None, created_by=user_id, files=files, **kw,
    )


@pytest.mark.asyncio
async def test_persist_generated_files_writes_bytes_then_rows(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id)
    storage = MemoryStorage()
    files = [
        chat_files.GeneratedFileInput("a.docx", fs.minimal_docx()),
        chat_files.GeneratedFileInput("b.csv", b"x,y\n1,2\n"),
    ]
    result = await _persist(db_session, storage, test_workspace.id, session.id, test_user.id, files)
    assert result.failed == []
    assert len(result.rows) == 2
    for row, f in zip(result.rows, files):
        assert storage.objects[f"generated/{test_workspace.id}/{row.id}"] == f.data
        assert row.origin == "generated"
        assert row.created_by == test_user.id
        assert row.session_id == session.id
        assert row.sha256 == hashlib.sha256(f.data).hexdigest()
    stored = (await db_session.execute(select(ChatFile))).scalars().all()
    assert len(stored) == 2


@pytest.mark.asyncio
async def test_persist_generated_files_links_the_message(db_session, test_workspace, test_user):
    from app.models.chat import ChatMessage

    agent, session = await _session(db_session, test_workspace.id)
    message = ChatMessage(session_id=session.id, role="assistant", content="x")
    db_session.add(message)
    await db_session.commit()
    message_id = message.id
    result = await chat_files.persist_generated_files(
        db_session, MemoryStorage(), workspace_id=test_workspace.id, session_id=session.id,
        message_id=message_id, execution_id=None, created_by=test_user.id,
        files=[chat_files.GeneratedFileInput("a.csv", b"a\n1\n")],
    )
    assert result.rows[0].message_id == message_id


@pytest.mark.asyncio
async def test_persist_generated_files_stores_the_sniffed_type_not_the_given_one(
    db_session, test_workspace, test_user
):
    agent, session = await _session(db_session, test_workspace.id)
    result = await _persist(
        db_session, MemoryStorage(), test_workspace.id, session.id, test_user.id,
        [
            chat_files.GeneratedFileInput("report.docx", fs.pdf_bytes()),
            chat_files.GeneratedFileInput("data.json", b'{"a": 1}'),
        ],
    )
    assert [r.mime_type for r in result.rows] == ["application/pdf", "application/json"]
    assert result.rows[1].category == "document"


@pytest.mark.asyncio
async def test_persist_generated_files_refuses_a_type_off_the_allow_list(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id)
    storage = MemoryStorage()
    result = await _persist(
        db_session, storage, test_workspace.id, session.id, test_user.id,
        [
            chat_files.GeneratedFileInput("a.bin", fs.exe_bytes()),
            chat_files.GeneratedFileInput("b.csv", "caf\xe9,1\n".encode("latin-1")),
        ],
    )
    assert result.rows == []
    assert result.failed == [("a.bin", "type_not_allowed"), ("b.csv", "invalid_file")]
    assert storage.objects == {}
    assert (await db_session.execute(select(ChatFile))).scalars().all() == []


@pytest.mark.asyncio
async def test_html_text_is_stored_as_text_plain(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id)
    result = await _persist(
        db_session, MemoryStorage(), test_workspace.id, session.id, test_user.id,
        [chat_files.GeneratedFileInput("a.html", b"<html><body>x</body></html>")],
    )
    assert result.rows[0].mime_type == "text/plain"


@pytest.mark.asyncio
async def test_persist_generated_files_reports_a_failed_write_and_keeps_the_others(
    db_session, test_workspace, test_user
):
    agent, session = await _session(db_session, test_workspace.id)
    storage = MemoryStorage()
    storage.fail_upload_nth = 1
    result = await _persist(
        db_session, storage, test_workspace.id, session.id, test_user.id,
        [
            chat_files.GeneratedFileInput("a.docx", fs.minimal_docx()),
            chat_files.GeneratedFileInput("b.csv", b"a\n1\n"),
        ],
    )
    assert result.failed == [("a.docx", "storage_error")]
    assert [r.filename for r in result.rows] == ["b.csv"]


@pytest.mark.asyncio
async def test_persist_generated_files_removes_objects_when_the_commit_fails(
    db_session, test_workspace, test_user, monkeypatch
):
    agent, session = await _session(db_session, test_workspace.id)
    ws_id, session_id, user_id = test_workspace.id, session.id, test_user.id
    storage = MemoryStorage()

    async def boom():
        raise RuntimeError("commit failed")

    monkeypatch.setattr(db_session, "commit", boom)
    with pytest.raises(RuntimeError):
        await _persist(
            db_session, storage, ws_id, session_id, user_id,
            [
                chat_files.GeneratedFileInput("a.docx", fs.minimal_docx()),
                chat_files.GeneratedFileInput("b.csv", b"a\n1\n"),
            ],
        )
    assert storage.objects == {}
    assert len([c for c in storage.calls if c[0] == "delete_all_versions"]) == 2


@pytest.mark.asyncio
async def test_delivered_payload_shape(db_session, test_workspace):
    row = await make_chat_file(db_session, test_workspace.id, origin="generated", filename="r.csv")
    payload = chat_files.delivered_payload([row])
    assert len(payload) == 1
    assert set(payload[0]) == {"id", "filename", "mime_type", "size", "category", "expires_at"}
    assert payload[0]["id"] == row.id
    assert payload[0]["expires_at"] == row.expires_at.isoformat()


# ---- link, mark deleted, lookup (R9, R10, R16) ----


async def _message(db, session_id):
    from app.models.chat import ChatMessage

    message = ChatMessage(session_id=session_id, role="user", content="hi")
    db.add(message)
    await db.commit()
    return message.id


@pytest.mark.asyncio
async def test_link_attachments_links_unsent_uploads_of_the_session(db_session, test_workspace):
    agent, session = await _session(db_session, test_workspace.id)
    message_id = await _message(db_session, session.id)
    a = await make_chat_file(db_session, test_workspace.id, session_id=session.id)
    b = await make_chat_file(db_session, test_workspace.id, session_id=session.id)
    rows = await chat_files.link_attachments(
        db_session, workspace_id=test_workspace.id, session_id=session.id,
        message_id=message_id, ids=[a.id, b.id],
    )
    assert {r.id for r in rows} == {a.id, b.id}
    assert all(r.message_id == message_id for r in rows)


@pytest.mark.parametrize(
    "case", ["unknown", "other_session", "other_workspace", "generated", "deleted", "expired", "linked"]
)
@pytest.mark.asyncio
async def test_link_attachments_rejects_bad_ids(db_session, test_workspace, test_user, case):
    from app.models.workspace import Workspace

    agent, session = await _session(db_session, test_workspace.id)
    _, other_session = await _session(db_session, test_workspace.id, name="Other agent")
    message_id = await _message(db_session, session.id)
    now = datetime.now(timezone.utc)
    overrides = {"session_id": session.id}
    if case == "other_session":
        overrides["session_id"] = other_session.id
    elif case == "other_workspace":
        other = Workspace(name="Other", owner_id=test_user.id)
        db_session.add(other)
        await db_session.commit()
        overrides["workspace_id"] = other.id
    elif case == "generated":
        overrides["origin"] = "generated"
    elif case == "deleted":
        overrides["deleted_at"] = now
    elif case == "expired":
        overrides["expires_at"] = now - timedelta(seconds=1)
    elif case == "linked":
        overrides["message_id"] = await _message(db_session, session.id)
    ws = overrides.pop("workspace_id", test_workspace.id)
    row = await make_chat_file(db_session, ws, **overrides)
    file_id = "no-such-id" if case == "unknown" else row.id
    with pytest.raises(BadRequestException) as exc:
        await chat_files.link_attachments(
            db_session, workspace_id=test_workspace.id, session_id=session.id,
            message_id=message_id, ids=[file_id],
        )
    assert exc.value.detail == "attachment_not_found"


@pytest.mark.asyncio
async def test_link_attachments_is_all_or_nothing(db_session, test_workspace):
    agent, session = await _session(db_session, test_workspace.id)
    message_id = await _message(db_session, session.id)
    good = await make_chat_file(db_session, test_workspace.id, session_id=session.id)
    with pytest.raises(BadRequestException):
        await chat_files.link_attachments(
            db_session, workspace_id=test_workspace.id, session_id=session.id,
            message_id=message_id, ids=[good.id, "missing"],
        )
    await db_session.refresh(good)
    assert good.message_id is None


@pytest.mark.asyncio
async def test_link_attachments_counts_duplicate_ids_once(db_session, test_workspace):
    agent, session = await _session(db_session, test_workspace.id)
    message_id = await _message(db_session, session.id)
    a = await make_chat_file(db_session, test_workspace.id, session_id=session.id)
    rows = await chat_files.link_attachments(
        db_session, workspace_id=test_workspace.id, session_id=session.id,
        message_id=message_id, ids=[a.id, a.id],
    )
    assert [r.id for r in rows] == [a.id]


@pytest.mark.asyncio
async def test_mark_session_files_deleted_marks_pending_and_skips_purged(db_session, test_workspace):
    agent, session = await _session(db_session, test_workspace.id)
    now = datetime.now(timezone.utc)
    live = await make_chat_file(db_session, test_workspace.id, session_id=session.id)
    purged = await make_chat_file(db_session, test_workspace.id, session_id=session.id, purged_at=now)
    already = await make_chat_file(
        db_session, test_workspace.id, session_id=session.id, deleted_at=now - timedelta(hours=1)
    )
    already_deleted_at = already.deleted_at
    count = await chat_files.mark_session_files_deleted(db_session, session.id, now=now)
    await db_session.commit()
    assert count == 1
    for row in (live, purged, already):
        await db_session.refresh(row)
    assert live.deleted_at == now and live.purge_pending is True
    assert purged.deleted_at is None and purged.purge_pending is False
    assert already.deleted_at == already_deleted_at and already.purge_pending is False


@pytest.mark.asyncio
async def test_chat_file_or_404_scopes_to_the_workspace(db_session, test_workspace, test_user):
    from app.models.workspace import Workspace
    from app.utils.errors import NotFoundException

    row = await make_chat_file(db_session, test_workspace.id)
    assert (await chat_files.chat_file_or_404(db_session, test_workspace.id, row.id)).id == row.id
    other = Workspace(name="Other", owner_id=test_user.id)
    db_session.add(other)
    await db_session.commit()
    with pytest.raises(NotFoundException) as exc:
        await chat_files.chat_file_or_404(db_session, other.id, row.id)
    assert exc.value.detail == "File not found"
    with pytest.raises(NotFoundException):
        await chat_files.chat_file_or_404(db_session, test_workspace.id, "unknown")


def test_require_active_raises_gone_for_expired_and_deleted():
    from app.utils.errors import GoneException

    chat_files.require_active(_row(), NOW)
    for row in (_row(expires_at=NOW), _row(purged_at=NOW), _row(deleted_at=NOW)):
        with pytest.raises(GoneException) as exc:
            chat_files.require_active(row, NOW)
        assert exc.value.status_code == 410


async def test_load_history_files_returns_only_user_images_in_order(db_session, test_workspace, test_user):
    from app.models.chat import ChatMessage

    _, session = await _session(db_session, test_workspace.id, test_user.id)
    _, other_session = await _session(db_session, test_workspace.id, test_user.id, name="Other")
    user = ChatMessage(session_id=session.id, role="user", content="u")
    assistant = ChatMessage(session_id=session.id, role="assistant", content="a")
    other_user = ChatMessage(session_id=other_session.id, role="user", content="o")
    db_session.add_all([user, assistant, other_user])
    await db_session.commit()
    base = datetime.now(timezone.utc)
    common = dict(session_id=session.id, category="image", mime_type="image/png")
    second = await make_chat_file(db_session, test_workspace.id, message_id=user.id, created_at=base + timedelta(seconds=2), **common)
    first = await make_chat_file(db_session, test_workspace.id, message_id=user.id, created_at=base + timedelta(seconds=1), **common)
    expired = await make_chat_file(db_session, test_workspace.id, message_id=user.id, created_at=base + timedelta(seconds=3), expires_at=base - timedelta(days=1), **common)
    deleted = await make_chat_file(db_session, test_workspace.id, message_id=user.id, created_at=base + timedelta(seconds=4), deleted_at=base, **common)
    await make_chat_file(db_session, test_workspace.id, message_id=user.id, session_id=session.id)  # a document
    await make_chat_file(db_session, test_workspace.id, message_id=assistant.id, **common)  # an assistant row
    await make_chat_file(db_session, test_workspace.id, message_id=other_user.id, session_id=other_session.id, category="image", mime_type="image/png")

    found = await chat_files.load_history_files(db_session, session.id, [user.id])
    assert list(found) == [user.id]
    assert [row.id for row in found[user.id]] == [first.id, second.id, expired.id, deleted.id]
    assert await chat_files.load_history_files(db_session, session.id, []) == {}
