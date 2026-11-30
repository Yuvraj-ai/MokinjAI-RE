"""The image branch of the chat upload route (chat image upload spec R4, R5)."""
import io
import logging

import pytest
from PIL import Image
from sqlalchemy import select

from app.config import get_settings
from app.models.agent import Agent
from app.models.chat import ChatSession
from app.models.chat_file import ChatFile
from app.models.llm_profile import LlmProfile
from app.models.workspace import Workspace
from app.services import chat_files
from app.services.api_keys import create_key
from app.services.image_processing import ImageProcessingFailed
from unit_tests.factories import build_model
from unit_tests.file_samples import exe_bytes, pdf_bytes
from unit_tests.image_samples import (
    bmp_bytes,
    bomb_png,
    gif_frames,
    heic_bytes,
    jpeg_with_exif,
    real_jpeg,
    real_png,
    real_webp,
    tiff_bytes,
    truncated_jpeg,
)

IMAGE_FILES = {"media_upload": ["image"], "document_upload": True, "document_output": False}


async def _agent(db, workspace_id, files=IMAGE_FILES, input_modalities=("text", "image"), name="Imager"):
    profile = build_model(workspace_id, name=f"m-{name}", input_modalities=list(input_modalities))
    db.add(profile)
    await db.flush()
    agent = Agent(
        workspace_id=workspace_id, name=name, llm_profile_id=profile.id, system_prompt="", params={},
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
    async def go(session_id, filename, data, content_type="application/octet-stream", headers=None):
        return await client.post(
            f"{base}/sessions/{session_id}/files",
            files={"file": (filename, data, content_type)},
            headers=headers or auth_headers,
        )

    return go


async def _rows(session_factory):
    async with session_factory() as db:
        return list((await db.execute(select(ChatFile))).scalars())


async def test_original_bytes_are_untouched_and_two_objects_stored(
    upload, chat_session, test_workspace, session_factory, memory_storage
):
    data = jpeg_with_exif()
    res = await upload(chat_session.id, "photo.jpg", data, "image/jpeg")
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["category"] == "image"
    assert body["mime_type"] == "image/jpeg"
    assert (body["width"], body["height"]) == (40, 80)
    key = f"chat-uploads/{test_workspace.id}/{body['id']}"
    assert set(memory_storage.objects) == {key, f"{key}.model"}
    assert memory_storage.objects[key] == data
    original = Image.open(io.BytesIO(memory_storage.objects[key]))
    assert original.getexif().get_ifd(0x8825)
    model = Image.open(io.BytesIO(memory_storage.objects[f"{key}.model"]))
    assert not model.getexif()
    (row,) = await _rows(session_factory)
    assert row.model_storage_key == f"{key}.model"
    assert row.message_id is None
    assert row.storage_key == key


@pytest.mark.parametrize(
    "name,data,mime",
    [
        ("a.png", real_png(), "image/png"),
        ("a.jpg", real_jpeg(), "image/jpeg"),
        ("a.webp", real_webp(), "image/webp"),
        ("a.gif", gif_frames(10), "image/gif"),
    ],
)
async def test_each_allowed_type_is_accepted(upload, chat_session, memory_storage, name, data, mime):
    res = await upload(chat_session.id, name, data, mime)
    assert res.status_code == 201, res.text
    assert res.json()["mime_type"] == mime
    original = next(v for k, v in memory_storage.objects.items() if not k.endswith(".model"))
    assert original == data
    model = next(v for k, v in memory_storage.objects.items() if k.endswith(".model"))
    assert getattr(Image.open(io.BytesIO(model)), "n_frames", 1) == 1


async def test_switch_off_and_model_without_image(
    upload, db_session, test_workspace, session_factory, memory_storage
):
    off = await _agent(db_session, test_workspace.id, files=None, name="Off")
    off_session = await _session(db_session, test_workspace.id, off.id)
    res = await upload(off_session.id, "a.png", real_png(), "image/png")
    assert res.status_code == 400 and res.json() == {"detail": "media_upload_off"}
    text = await _agent(db_session, test_workspace.id, input_modalities=("text",), name="Text")
    text_session = await _session(db_session, test_workspace.id, text.id)
    res = await upload(text_session.id, "a.png", real_png(), "image/png")
    assert res.status_code == 400 and res.json() == {"detail": "media_type_not_supported"}
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}


async def test_over_the_size_limit_is_file_too_large(
    upload, chat_session, monkeypatch, session_factory, memory_storage
):
    monkeypatch.setattr(get_settings(), "IMAGE_MAX_BYTES", 1000)

    async def fail(_data):
        raise AssertionError("the worker must not start")

    monkeypatch.setattr(chat_files, "process_image", fail)

    noise = Image.effect_noise((100, 100), 80)
    buffer = io.BytesIO()
    noise.save(buffer, "PNG")
    data = buffer.getvalue()
    assert len(data) > 1000
    res = await upload(chat_session.id, "a.png", data, "image/png")
    assert res.status_code == 400 and res.json() == {"detail": "file_too_large"}
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}


async def test_heic_is_image_type_not_supported(upload, chat_session):
    for name, data in (("a.heic", heic_bytes()), ("a.bmp", bmp_bytes()), ("a.tiff", tiff_bytes())):
        res = await upload(chat_session.id, name, data, "image/png")
        assert res.status_code == 400, name
        assert res.json() == {"detail": "image_type_not_supported"}, name
    res = await upload(chat_session.id, "a.png", exe_bytes(), "image/png")
    assert res.status_code == 400
    assert "type_mismatch" in res.text


async def test_heic_with_image_upload_off_still_answers_image_type_not_supported(
    upload, db_session, test_workspace
):
    off = await _agent(db_session, test_workspace.id, files=None, name="Off2")
    off_session = await _session(db_session, test_workspace.id, off.id)
    res = await upload(off_session.id, "a.heic", heic_bytes(), "image/heic")
    assert res.status_code == 400
    assert res.json() == {"detail": "image_type_not_supported"}


async def test_a_pdf_renamed_png_is_a_document_not_an_image(
    upload, chat_session, db_session, test_workspace, monkeypatch, memory_storage
):
    async def fail(_data):
        raise AssertionError("Pillow must not see a PDF")

    monkeypatch.setattr(chat_files, "process_image", fail)
    res = await upload(chat_session.id, "a.png", pdf_bytes(), "image/png")
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["category"] == "document"
    assert body["mime_type"] == "application/pdf"
    assert len(memory_storage.objects) == 1
    off = await _agent(
        db_session, test_workspace.id,
        files={"media_upload": ["image"], "document_upload": False}, name="NoDocs",
    )
    off_session = await _session(db_session, test_workspace.id, off.id)
    res = await upload(off_session.id, "a.png", pdf_bytes(), "image/png")
    assert res.status_code == 400 and res.json() == {"detail": "document_upload_off"}


async def test_svg_is_never_an_image(upload, chat_session, db_session, test_workspace, monkeypatch):
    async def fail(_data):
        raise AssertionError("an SVG is text")

    monkeypatch.setattr(chat_files, "process_image", fail)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
    res = await upload(chat_session.id, "a.svg", svg, "image/svg+xml")
    assert res.status_code == 201, res.text
    assert res.json()["category"] == "document"
    assert res.json()["mime_type"] == "text/plain"
    off = await _agent(
        db_session, test_workspace.id,
        files={"media_upload": ["image"], "document_upload": False}, name="NoDocs2",
    )
    off_session = await _session(db_session, test_workspace.id, off.id)
    res = await upload(off_session.id, "a.svg", svg, "image/svg+xml")
    assert res.status_code == 400 and res.json() == {"detail": "document_upload_off"}


async def test_pixel_bomb_is_422_image_rejected(
    upload, chat_session, caplog, session_factory, memory_storage
):
    with caplog.at_level(logging.WARNING):
        res = await upload(chat_session.id, "a.png", bomb_png(7000, 7000), "image/png")
    assert res.status_code == 422
    assert res.json() == {"detail": "image_rejected"}
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}
    assert any(r.levelno == logging.WARNING and "pixel_cap" in r.getMessage() for r in caplog.records)


async def test_corrupt_image_is_422(upload, chat_session):
    res = await upload(chat_session.id, "a.jpg", truncated_jpeg(), "image/jpeg")
    assert res.status_code == 422


async def test_worker_crash_is_500_and_stores_nothing(
    upload, chat_session, monkeypatch, session_factory, memory_storage
):
    async def crash(_data):
        raise ImageProcessingFailed("boom")

    monkeypatch.setattr(chat_files, "process_image", crash)
    res = await upload(chat_session.id, "a.png", real_png(), "image/png")
    assert res.status_code == 500
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}


async def test_storage_failure_after_the_first_object_removes_it(
    upload, chat_session, session_factory, memory_storage
):
    memory_storage.fail_upload_nth = 2
    res = await upload(chat_session.id, "a.png", real_png(), "image/png")
    assert res.status_code == 500
    assert res.json() == {"detail": "The file could not be stored"}
    assert memory_storage.objects == {}
    assert await _rows(session_factory) == []


async def test_failed_insert_removes_both_objects(
    chat_session, db_session, test_workspace, test_user, monkeypatch, memory_storage
):
    from app.services.chat_files import store_chat_upload

    agent = await db_session.get(Agent, chat_session.agent_id)
    profile = await db_session.get(LlmProfile, agent.llm_profile_id)

    async def boom():
        raise RuntimeError("insert failed")

    monkeypatch.setattr(db_session, "commit", boom)
    with pytest.raises(RuntimeError):
        await store_chat_upload(
            db_session, memory_storage, session=chat_session, agent=agent, profile=profile,
            user_id=test_user.id, filename="a.png", data=real_png(),
        )
    assert memory_storage.objects == {}


async def test_v1_session_and_other_workspace_are_404(
    upload, db_session, test_workspace, test_user, session_factory, memory_storage
):
    agent = await _agent(db_session, test_workspace.id, name="V1")
    key, _ = await create_key(db_session, workspace_id=test_workspace.id, user_id=test_user.id, name="K")
    v1_session = await _session(db_session, test_workspace.id, agent.id, api_key_id=key.id)
    other = Workspace(name="Other", owner_id=test_user.id)
    db_session.add(other)
    await db_session.commit()
    other_agent = await _agent(db_session, other.id, name="Theirs")
    theirs = await _session(db_session, other.id, other_agent.id)
    for sid in (v1_session.id, theirs.id):
        res = await upload(sid, "a.png", real_png(), "image/png")
        assert res.status_code == 404
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}


async def test_viewer_cannot_upload(upload, chat_session, viewer_headers, session_factory, memory_storage):
    res = await upload(chat_session.id, "a.png", real_png(), "image/png", headers=viewer_headers)
    assert res.status_code == 403
    assert await _rows(session_factory) == []
    assert memory_storage.objects == {}
