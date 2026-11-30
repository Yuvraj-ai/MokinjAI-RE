"""stream_turn rebuilds image history and replaces images near the threshold (spec R9, R10)."""
import base64
from datetime import datetime, timedelta, timezone

import pytest

from app.config import get_settings
from app.models.chat import ChatMessage
from app.services import agent_runtime, media_history
from app.services.media_history import (
    NOTE_NO_IMAGE_SUPPORT,
    NOTE_NO_MESSAGE,
    NOTE_SAVED_SPACE,
)
from unit_tests.file_tools_helpers import Capture, encryption_key, install_runtime, setup_agent  # noqa: F401
from unit_tests.image_runtime_helpers import (
    IMAGE_FILES,
    IMAGE_PROFILE,
    add_chat_file,
    use_storage,
)
from unit_tests.image_samples import real_jpeg

JPEG = real_jpeg(8, 8)
B64 = base64.b64encode(JPEG).decode()


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _earlier_turn(db, workspace, chat_session, storage, *, text="earlier", images=1, documents=0):
    user = ChatMessage(session_id=chat_session.id, role="user", content=text)
    db.add(user)
    await db.flush()
    assistant = ChatMessage(session_id=chat_session.id, role="assistant", content="seen", status="completed")
    db.add(assistant)
    await db.commit()
    rows = []
    for i in range(images):
        rows.append(
            await add_chat_file(
                db, storage, workspace.id, chat_session.id, message_id=user.id, model_data=JPEG,
                created_at=datetime.now(timezone.utc) + timedelta(seconds=i),
            )
        )
    for _ in range(documents):
        rows.append(
            await add_chat_file(db, storage, workspace.id, chat_session.id, category="document", message_id=user.id)
        )
    return user, rows


async def _run(db_session, session_factory, workspace, monkeypatch, storage, *, setup=None, content="and now?", file_features=True, before=None, ids=None):
    kw = dict(files=IMAGE_FILES, profile_fields=dict(IMAGE_PROFILE))
    kw.update(setup or {})
    agent, chat_session, execution = await setup_agent(db_session, workspace, **kw)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    use_storage(monkeypatch, storage)
    if before:
        await before(agent, chat_session)
    kwargs = {"file_features": True} if file_features else {}
    events = [
        e async for e in agent_runtime.stream_turn(
            workspace.id, chat_session.id, content, execution.id, attachment_ids=list(ids or ()), **kwargs
        )
    ]
    return capture, agent, chat_session, events


def _images(content):
    return [b for b in content if isinstance(b, dict) and b.get("type") == "image"] if isinstance(content, list) else []


async def test_history_images_are_resent(db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key):
    async def before(agent, chat_session):
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage)

    capture, *_ = await _run(db_session, session_factory, test_workspace, monkeypatch, memory_storage, before=before)
    messages = capture.payloads[-1]["messages"]
    assert [m.type for m in messages] == ["human", "ai", "human"]
    assert messages[0].content == [
        {"type": "text", "text": "earlier"},
        {"type": "image", "base64": B64, "mime_type": "image/jpeg"},
    ]
    assert messages[2].content == "and now?"


async def test_history_row_with_empty_content_and_documents_is_never_empty(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    async def before(agent, chat_session):
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage, text="", images=0, documents=1)

    capture, *_ = await _run(db_session, session_factory, test_workspace, monkeypatch, memory_storage, before=before)
    messages = capture.payloads[-1]["messages"]
    assert messages[0].content == NOTE_NO_MESSAGE
    for message in messages:
        assert message.content
        assert not (isinstance(message.content, str) and not message.content.strip())


async def test_history_notes_when_model_swapped_to_text_only(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    async def before(agent, chat_session):
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage)

    capture, *_ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage, before=before,
        setup={"profile_fields": {"input_modalities": ["text"]}},
    )
    assert capture.payloads[-1]["messages"][0].content == "earlier\n" + NOTE_NO_IMAGE_SUPPORT
    assert memory_storage.downloads == []


async def test_history_note_when_switch_turned_off(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    async def before(agent, chat_session):
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage)

    capture, *_ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage, before=before,
        setup={"files": {"document_upload": True}},
    )
    assert capture.payloads[-1]["messages"][0].content == "earlier\n" + NOTE_NO_IMAGE_SUPPORT
    assert memory_storage.downloads == []


async def test_threshold_replaces_the_oldest_image_not_the_new_one(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    def counter(messages, *, tokens_per_image=85, **kwargs):
        count = sum(
            1 for m in messages if isinstance(m.content, list) for b in m.content if b.get("type") == "image"
        )
        return 100 * count + 50

    monkeypatch.setattr(media_history, "count_tokens_approximately", counter)

    async def before(agent, chat_session):
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage, text="one", images=2)
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage, text="two", images=1)

    # Three earlier images; the threshold of 250 tokens allows two images in all.
    capture, *_ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage, before=before,
        setup={"profile_fields": {**IMAGE_PROFILE, "compaction_at_tokens": 250}},
    )
    messages = capture.payloads[-1]["messages"]
    first, second = messages[0], messages[2]
    assert len(_images(first.content)) == 1
    assert {"type": "text", "text": NOTE_SAVED_SPACE} in first.content
    assert len(_images(second.content)) == 1


async def test_new_turn_image_is_never_replaced(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    monkeypatch.setattr(media_history, "count_tokens_approximately", lambda m, **k: 10_000)

    holder = []

    async def before(agent, chat_session):
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage, images=2)
        row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, model_data=JPEG)
        holder.append(row.id)

    capture, agent, chat_session, events = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage, before=before, ids=holder,
        setup={"profile_fields": {**IMAGE_PROFILE, "compaction_at_tokens": 100}},
    )
    messages = capture.payloads[-1]["messages"]
    assert NOTE_SAVED_SPACE in str(messages[0].content)
    assert len(_images(messages[0].content)) == 0
    assert len(_images(messages[-1].content)) == 1
    assert events[-1]["event"] == "done"


async def test_provider_override_is_used(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    monkeypatch.setattr(get_settings(), "IMAGE_TOKENS_ESTIMATE_BY_PROVIDER", {"openai": 7})
    seen = []

    def counter(messages, *, tokens_per_image=85, **kwargs):
        seen.append(tokens_per_image)
        return 0

    monkeypatch.setattr(media_history, "count_tokens_approximately", counter)

    async def before(agent, chat_session):
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage)

    await _run(db_session, session_factory, test_workspace, monkeypatch, memory_storage, before=before)
    assert seen and set(seen) == {7}


async def test_without_file_features_history_is_the_existing_comprehension(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    async def before(agent, chat_session):
        await _earlier_turn(db_session, test_workspace, chat_session, memory_storage)

    capture, *_ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage, before=before, file_features=False,
    )
    messages = capture.payloads[-1]["messages"]
    assert [m.content for m in messages] == ["earlier", "seen", "and now?"]
    assert memory_storage.downloads == []
