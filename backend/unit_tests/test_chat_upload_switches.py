"""The upload seam: file switches first, then the model's inputs (agent files spec R8)."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.agent import Agent
from app.models.chat import ChatSession
from app.models.chat_file import ChatFile
from app.services.chat_files import check_upload_allowed, store_chat_upload
from app.utils.errors import BadRequestException
from unit_tests import file_samples as fs
from unit_tests.fakes_storage import MemoryStorage
from unit_tests.image_samples import real_png

TEXT_ONLY = SimpleNamespace(input_modalities=["text"])
WITH_IMAGE = SimpleNamespace(input_modalities=["text", "image"])


def _agent(**files):
    return SimpleNamespace(files=files or None)


def _refused(agent, profile, category) -> str:
    with pytest.raises(BadRequestException) as exc:
        check_upload_allowed(agent, profile, category)
    return exc.value.detail


def test_document_refused_with_the_switch_off():
    assert _refused(SimpleNamespace(files=None), None, "document") == "document_upload_off"
    assert _refused(_agent(document_output=True), None, "document") == "document_upload_off"


def test_document_allowed_with_the_switch_on():
    assert check_upload_allowed(_agent(document_upload=True), None, "document") is None


def test_image_refused_with_media_upload_off():
    agent = _agent(document_upload=True)
    assert _refused(agent, WITH_IMAGE, "image") == "media_upload_off"


def test_image_refused_when_the_model_lacks_image():
    agent = _agent(media_upload=["image"])
    assert _refused(agent, TEXT_ONLY, "image") == "media_type_not_supported"
    assert _refused(agent, None, "image") == "media_type_not_supported"
    assert check_upload_allowed(agent, WITH_IMAGE, "image") is None


def test_switch_is_checked_before_the_model():
    assert _refused(SimpleNamespace(files=None), TEXT_ONLY, "image") == "media_upload_off"


def test_other_categories_are_unchanged():
    assert check_upload_allowed(SimpleNamespace(files=None), None, "other") is None


async def _session(db, workspace_id, files):
    agent = Agent(
        workspace_id=workspace_id, name="Helper", llm_profile_id=None, system_prompt="",
        params={}, files=files,
    )
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    session = ChatSession(workspace_id=workspace_id, agent_id=agent.id)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return agent, session


async def test_refusals_store_nothing(db_session, test_workspace, test_user):
    agent, session = await _session(db_session, test_workspace.id, None)
    storage = MemoryStorage()
    with pytest.raises(BadRequestException) as exc:
        await store_chat_upload(
            db_session, storage, session=session, agent=agent, profile=None,
            user_id=test_user.id, filename="r.docx", data=fs.minimal_docx(),
        )
    assert exc.value.detail == "document_upload_off"
    assert storage.objects == {}
    assert (await db_session.execute(select(ChatFile))).scalars().all() == []


async def test_image_with_switch_and_model_is_stored(
    db_session, test_workspace, test_user
):
    agent, session = await _session(db_session, test_workspace.id, {"media_upload": ["image"]})
    storage = MemoryStorage()
    row = await store_chat_upload(
        db_session, storage, session=session, agent=agent, profile=WITH_IMAGE,
        user_id=test_user.id, filename="a.png", data=real_png(),
    )
    assert row.category == "image"
    assert row.model_storage_key == row.storage_key + ".model"
    assert len(storage.objects) == 2
