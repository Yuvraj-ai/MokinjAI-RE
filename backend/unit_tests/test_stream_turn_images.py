"""stream_turn builds the current turn's content blocks (chat image upload spec R8)."""
import base64
import logging

import pytest
from sqlalchemy import select

from app.models.chat import ChatSession
from app.models.execution import Execution
from app.services import agent_runtime
from app.services.media_history import NOTE_NO_MESSAGE, NOTE_UNAVAILABLE
from unit_tests.file_tools_helpers import Capture, encryption_key, install_runtime, setup_agent  # noqa: F401
from unit_tests.image_runtime_helpers import (
    IMAGE_FILES,
    IMAGE_PROFILE,
    add_chat_file,
    user_messages,
    use_storage,
)
from unit_tests.image_samples import real_jpeg

JPEG = real_jpeg(8, 8)
B64 = base64.b64encode(JPEG).decode()
IMAGE_BLOCK = {"type": "image", "base64": B64, "mime_type": "image/jpeg"}


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _run(db_session, session_factory, workspace, monkeypatch, memory_storage, *, content, rows, **kw):
    kw.setdefault("files", IMAGE_FILES)
    kw.setdefault("profile_fields", IMAGE_PROFILE)
    _, chat_session, execution = await setup_agent(db_session, workspace, **kw)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    use_storage(monkeypatch, memory_storage)
    made = []
    for spec in rows:
        made.append(
            await add_chat_file(db_session, memory_storage, workspace.id, chat_session.id, model_data=JPEG, **spec)
        )
    events = [
        e
        async for e in agent_runtime.stream_turn(
            workspace.id, chat_session.id, content, execution.id,
            file_features=True, attachment_ids=[r.id for r in made],
        )
    ]
    return capture, chat_session, execution, made, events


def _last(capture):
    return capture.payloads[-1]["messages"][-1]


async def test_new_turn_has_text_and_image_blocks(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    capture, _, execution, rows, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage,
        content="what is this", rows=[{}],
    )
    assert _last(capture).content == [{"type": "text", "text": "what is this"}, IMAGE_BLOCK]
    await db_session.refresh(execution)
    assert B64 not in str(execution.input_data)


async def test_empty_text_omits_the_text_block(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    capture, chat_session, _, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage, content="", rows=[{}],
    )
    assert _last(capture).content == [IMAGE_BLOCK]
    await db_session.refresh(chat_session)
    assert chat_session.title == "New session"
    (user,) = await user_messages(db_session, chat_session.id)
    assert user.content == ""


async def test_whitespace_text_omits_the_text_block(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    capture, chat_session, _, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage, content="   \n", rows=[{}],
    )
    assert _last(capture).content == [IMAGE_BLOCK]
    for message in capture.payloads[-1]["messages"]:
        if isinstance(message.content, list):
            assert all(b.get("type") != "text" or b["text"].strip() for b in message.content)
    (user,) = await user_messages(db_session, chat_session.id)
    assert user.content == "   \n"


async def test_document_only_empty_text_sends_a_note_not_an_empty_string(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    capture, chat_session, _, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage,
        content="", rows=[{"category": "document"}],
    )
    assert _last(capture).content == "[The user attached files without a message.]"
    assert NOTE_NO_MESSAGE == "[The user attached files without a message.]"
    await db_session.refresh(chat_session)
    assert chat_session.title == "New session"
    (user,) = await user_messages(db_session, chat_session.id)
    assert user.content == ""


async def test_document_only_whitespace_text_sends_the_note(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    capture, *_ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage,
        content="  ", rows=[{"category": "document"}],
    )
    assert _last(capture).content == NOTE_NO_MESSAGE


async def test_turn_without_images_keeps_a_plain_string(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    capture, *_ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage, content="hi", rows=[],
    )
    assert _last(capture).content == "hi"


async def test_current_turn_image_missing_in_storage_is_a_note(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key, caplog
):
    with caplog.at_level(logging.WARNING):
        capture, _, _, rows, events = await _run(
            db_session, session_factory, test_workspace, monkeypatch, memory_storage,
            content="what is this", rows=[{"put_objects": False}],
        )
    assert _last(capture).content == "what is this\n" + NOTE_UNAVAILABLE
    assert events[-1]["event"] == "done"
    assert any(r.levelno == logging.WARNING for r in caplog.records)
