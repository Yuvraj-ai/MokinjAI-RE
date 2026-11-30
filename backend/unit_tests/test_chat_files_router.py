"""The chat-files router: metadata, download, preview, delete (file store spec R11, R12)."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.chat_file import ChatFile
from app.models.workspace import Workspace
from app.services.file_previews import PreviewBusy, PreviewFailed, PreviewRejected
from app.services.storage.base import StorageError

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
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

    async def make(
        workspace_id=None,
        *,
        data=b"%PDF-1.4 hello",
        store=True,
        expires=FUTURE,
        **overrides,
    ) -> ChatFile:
        counter["n"] += 1
        ws = workspace_id or test_workspace.id
        values = dict(
            workspace_id=ws,
            origin="chat_upload",
            category="document",
            filename="report.pdf",
            mime_type="application/pdf",
            size=len(data),
            sha256="0" * 64,
            storage_key=f"chat-uploads/{ws}/f{counter['n']}",
            expires_at=datetime.now(timezone.utc) + expires,
        )
        values.update(overrides)
        async with session_factory() as db:
            row = ChatFile(**values)
            db.add(row)
            await db.commit()
            await db.refresh(row)
        if store:
            storage.objects[row.storage_key] = data
        return row

    return make


async def reload(session_factory, file_id) -> ChatFile:
    async with session_factory() as db:
        return (await db.execute(select(ChatFile).where(ChatFile.id == file_id))).scalar_one()


async def test_metadata_returns_the_documented_fields(client, auth_headers, base, make_file):
    row = await make_file()
    res = await client.get(f"{base}/{row.id}", headers=auth_headers)
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {
        "id", "filename", "mime_type", "size", "category", "width", "height",
        "origin", "created_at", "expires_at", "status", "previewable",
    }
    assert body["id"] == row.id
    assert body["filename"] == "report.pdf"
    assert body["status"] == "active"
    assert body["previewable"] == "pdf"
    assert body["category"] == "document"
    assert body["origin"] == "chat_upload"


@pytest.mark.parametrize(
    "overrides,status",
    [
        ({"expires": PAST}, "expired"),
        ({"deleted_at": datetime.now(timezone.utc)}, "deleted"),
    ],
)
async def test_metadata_for_expired_and_deleted_files_answers_200_with_the_status(
    client, auth_headers, base, make_file, overrides, status
):
    row = await make_file(**overrides)
    res = await client.get(f"{base}/{row.id}", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["status"] == status


async def test_download_returns_bytes_with_every_header(client, auth_headers, base, make_file):
    row = await make_file(data=b"%PDF-1.4 body")
    res = await client.get(f"{base}/{row.id}/download", headers=auth_headers)
    assert res.status_code == 200
    assert res.content == b"%PDF-1.4 body"
    assert res.headers["content-type"] == "application/pdf"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["cache-control"] == "private, no-store"
    disposition = res.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="')
    assert "filename*=UTF-8''" in disposition


async def test_download_content_type_is_the_stored_type_not_a_declared_one(
    client, auth_headers, base, make_file
):
    row = await make_file(data=b"\x89PNG", filename="x.pdf", mime_type="image/png")
    res = await client.get(f"{base}/{row.id}/download", headers=auth_headers)
    assert res.headers["content-type"] == "image/png"
    assert res.headers["content-disposition"].startswith("attachment")


async def test_download_filename_with_quotes_and_crlf_cannot_inject_headers(
    client, auth_headers, base, make_file
):
    row = await make_file(filename='a"b\r\nX-Evil: 1.txt')
    res = await client.get(f"{base}/{row.id}/download", headers=auth_headers)
    assert res.status_code == 200
    assert "x-evil" not in res.headers
    disposition = res.headers["content-disposition"]
    ascii_part = disposition.split('filename="', 1)[1].split('"', 1)[0]
    assert ascii_part and all(c.isalnum() or c in "._-" for c in ascii_part)
    star = disposition.split("filename*=UTF-8''", 1)[1]
    assert "\r" not in star and "\n" not in star and '"' not in star
    assert "%0D%0A" in star


async def test_download_non_ascii_filename_is_percent_encoded(client, auth_headers, base, make_file):
    row = await make_file(filename="résumé.pdf")
    res = await client.get(f"{base}/{row.id}/download", headers=auth_headers)
    assert "filename*=UTF-8''r%C3%A9sum%C3%A9.pdf" in res.headers["content-disposition"]


@pytest.mark.parametrize(
    "mime,data",
    [
        ("image/png", b"\x89PNG"),
        ("image/jpeg", b"\xff\xd8"),
        ("image/webp", b"RIFF"),
        ("image/gif", b"GIF89a"),
        ("application/pdf", b"%PDF-1.4"),
    ],
)
async def test_preview_image_and_pdf_are_inline_without_csp_sandbox(
    client, auth_headers, base, make_file, mime, data
):
    row = await make_file(data=data, mime_type=mime)
    res = await client.get(f"{base}/{row.id}/preview", headers=auth_headers)
    assert res.status_code == 200
    assert res.content == data
    assert res.headers["content-type"] == mime
    assert res.headers["content-disposition"].startswith("inline")
    assert "content-security-policy" not in res.headers
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("mime", ["text/plain", "text/markdown", "application/json"])
async def test_preview_text_markdown_and_json_are_text_plain_with_csp_sandbox(
    client, auth_headers, base, make_file, mime
):
    row = await make_file(data=b"<script>alert(1)</script>", mime_type=mime, filename="n.txt")
    res = await client.get(f"{base}/{row.id}/preview", headers=auth_headers)
    assert res.status_code == 200
    assert res.headers["content-type"] == "text/plain; charset=utf-8"
    assert res.headers["content-security-policy"] == "sandbox"
    assert res.headers["content-disposition"].startswith("inline")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("mime", ["text/csv", XLSX])
async def test_preview_csv_and_xlsx_return_table_json(
    client, auth_headers, base, make_file, monkeypatch, mime
):
    table = {"sheets": [{"name": "S", "columns": ["a"], "rows": [["1"]], "truncated": False}], "note": None}
    seen = {}

    async def fake(data, mime_type):
        seen["mime"] = mime_type
        return table

    monkeypatch.setattr("app.routers.chat_files.build_table_preview", fake)
    row = await make_file(data=b"a\n1\n", mime_type=mime, filename="t")
    res = await client.get(f"{base}/{row.id}/preview", headers=auth_headers)
    assert res.status_code == 200
    assert res.json() == table
    assert seen["mime"] == mime
    assert res.headers["content-type"].startswith("application/json")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["cache-control"] == "private, no-store"
    assert "content-disposition" not in res.headers


@pytest.mark.parametrize(
    "mime", [DOCX, PPTX, "image/svg+xml", "text/html"]
)
async def test_preview_of_docx_pptx_svg_html_is_415_and_download_still_works(
    client, auth_headers, base, make_file, mime
):
    row = await make_file(data=b"<html></html>", mime_type=mime, filename="f.bin")
    res = await client.get(f"{base}/{row.id}/preview", headers=auth_headers)
    assert res.status_code == 415
    assert res.json()["detail"] == "preview_not_available"
    download = await client.get(f"{base}/{row.id}/download", headers=auth_headers)
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith("attachment")


@pytest.mark.parametrize(
    "error,status,detail",
    [
        (PreviewRejected("bad"), 422, "preview_failed"),
        (PreviewFailed("boom"), 500, "The preview could not be built"),
        (PreviewBusy("busy"), 503, "preview_busy"),
    ],
)
async def test_preview_failures_map_to_422_500_and_503(
    client, auth_headers, base, make_file, monkeypatch, error, status, detail
):
    async def fail(data, mime_type):
        raise error

    monkeypatch.setattr("app.routers.chat_files.build_table_preview", fail)
    row = await make_file(data=b"a\n", mime_type="text/csv", filename="t.csv")
    res = await client.get(f"{base}/{row.id}/preview", headers=auth_headers)
    assert res.status_code == status
    assert res.json()["detail"] == detail


@pytest.mark.parametrize("state", ["expired", "deleted", "unswept"])
@pytest.mark.parametrize("route", ["download", "preview", "delete"])
async def test_expired_and_deleted_answer_410_on_download_preview_and_delete(
    client, auth_headers, base, make_file, state, route
):
    if state == "expired":
        row = await make_file(expires=PAST, purged_at=datetime.now(timezone.utc), purge_pending=False)
    elif state == "deleted":
        row = await make_file(deleted_at=datetime.now(timezone.utc), purge_pending=True)
    else:
        row = await make_file(expires=PAST)  # past its expiry, the sweeper has not run yet
    if route == "delete":
        res = await client.delete(f"{base}/{row.id}", headers=auth_headers)
    else:
        res = await client.get(f"{base}/{row.id}/{route}", headers=auth_headers)
    assert res.status_code == 410


async def test_unknown_id_and_other_workspace_are_404_on_every_route(
    client, auth_headers, base, make_file, db_session, test_user
):
    other = Workspace(name="Other", owner_id=test_user.id)
    db_session.add(other)
    await db_session.commit()
    theirs = await make_file(other.id)
    for file_id in (theirs.id, "does-not-exist"):
        for method, suffix in (
            ("GET", ""),
            ("GET", "/download"),
            ("GET", "/preview"),
            ("DELETE", ""),
        ):
            res = await client.request(method, f"{base}/{file_id}{suffix}", headers=auth_headers)
            assert res.status_code == 404, (method, suffix, file_id)
            assert res.json()["detail"] == "File not found"


async def test_a_viewer_can_read_but_not_delete(client, viewer_headers, base, make_file, session_factory):
    row = await make_file()
    assert (await client.get(f"{base}/{row.id}", headers=viewer_headers)).status_code == 200
    assert (await client.get(f"{base}/{row.id}/download", headers=viewer_headers)).status_code == 200
    denied = await client.delete(f"{base}/{row.id}", headers=viewer_headers)
    assert denied.status_code == 403
    assert (await reload(session_factory, row.id)).deleted_at is None


async def test_delete_marks_the_row_answers_410_afterwards_and_purges_in_the_background(
    client, auth_headers, base, make_file, session_factory, storage
):
    row = await make_file()
    res = await client.delete(f"{base}/{row.id}", headers=auth_headers)
    assert res.status_code == 200
    assert res.json() == {"success": True}
    after = await reload(session_factory, row.id)
    assert after.deleted_at is not None
    assert after.purged_at is not None
    assert after.purge_pending is False
    assert ("delete_all_versions", row.storage_key) in storage.calls
    assert row.storage_key not in storage.objects
    assert (await client.get(f"{base}/{row.id}/download", headers=auth_headers)).status_code == 410
    assert (await client.delete(f"{base}/{row.id}", headers=auth_headers)).status_code == 410


async def test_a_failed_purge_leaves_the_row_pending_and_still_answers_200(
    client, auth_headers, base, make_file, session_factory, storage
):
    row = await make_file()
    storage.fail_delete_all_versions = 1
    res = await client.delete(f"{base}/{row.id}", headers=auth_headers)
    assert res.status_code == 200
    after = await reload(session_factory, row.id)
    assert after.deleted_at is not None
    assert after.purge_pending is True
    assert after.purged_at is None


async def test_a_missing_object_is_404_and_a_storage_read_failure_is_500(
    client, auth_headers, base, make_file, storage, monkeypatch
):
    gone = await make_file(store=False)
    for route in ("download", "preview"):
        res = await client.get(f"{base}/{gone.id}/{route}", headers=auth_headers)
        assert res.status_code == 404
        assert res.json()["detail"] == "Stored file not found"

    row = await make_file()

    async def broken(key):
        raise StorageError("b2 is down")

    monkeypatch.setattr(storage, "download_file", broken)
    for route in ("download", "preview"):
        res = await client.get(f"{base}/{row.id}/{route}", headers=auth_headers)
        assert res.status_code == 500
        assert res.json()["detail"] == "The file could not be read"
