"""media_history: resend earlier images, notes, and oldest-first replacement."""
import asyncio
import base64
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.config import get_settings
from app.services import media_history
from app.services.media_history import (
    NOTE_NO_IMAGE_SUPPORT,
    NOTE_NO_MESSAGE,
    NOTE_SAVED_SPACE,
    NOTE_UNAVAILABLE,
    build_history,
    compaction_threshold,
    fit_media_to_threshold,
    image_block,
    image_token_estimate,
    load_image_blocks,
    normalise_content,
)
from app.services.model_profiles import default_compaction_tokens
from unit_tests.fakes_storage import MemoryStorage
from unit_tests.image_samples import png_with_alpha, real_jpeg

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
JPEG = real_jpeg(8, 8)
PNG = png_with_alpha(8, 8)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def message(id_, role, content):
    return SimpleNamespace(id=id_, role=role, content=content)


_counter = {"n": 0}


def image_row(storage, data=JPEG, **overrides):
    _counter["n"] += 1
    n = _counter["n"]
    key = f"chat-uploads/ws/img{n}.model"
    storage.objects[key] = data
    values = dict(
        id=f"img{n:03d}",
        category="image",
        model_storage_key=key,
        created_at=NOW + timedelta(seconds=n),
        expires_at=NOW + timedelta(days=30),
        deleted_at=None,
        purged_at=None,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_user_rows_without_images_stay_plain_strings():
    storage = MemoryStorage()
    history = asyncio.run(
        build_history(
            [message("1", "user", "a"), message("2", "assistant", "b")],
            {}, model_supports_image=True, storage=storage, now=NOW,
        )
    )
    assert history == [HumanMessage(content="a"), AIMessage(content="b")]
    assert isinstance(history[0].content, str)


async def test_images_become_blocks_in_upload_order():
    storage = MemoryStorage()
    first, second = image_row(storage, JPEG), image_row(storage, PNG)
    history = await build_history(
        [message("1", "user", "look")], {"1": [first, second]},
        model_supports_image=True, storage=storage, now=NOW,
    )
    assert history[0].content == [
        {"type": "text", "text": "look"},
        {"type": "image", "base64": _b64(JPEG), "mime_type": "image/jpeg"},
        {"type": "image", "base64": _b64(PNG), "mime_type": "image/png"},
    ]


async def test_empty_text_omits_the_text_block():
    storage = MemoryStorage()
    row = image_row(storage)
    history = await build_history(
        [message("1", "user", "")], {"1": [row]}, model_supports_image=True, storage=storage, now=NOW
    )
    assert history[0].content == [{"type": "image", "base64": _b64(JPEG), "mime_type": "image/jpeg"}]


async def test_whitespace_row_in_history_is_treated_as_empty():
    storage = MemoryStorage()
    row = image_row(storage)
    history = await build_history(
        [message("1", "user", "  \n")], {"1": [row]}, model_supports_image=True, storage=storage, now=NOW
    )
    assert [b["type"] for b in history[0].content] == ["image"]
    history = await build_history(
        [message("2", "user", "  \n")], {}, model_supports_image=True, storage=storage, now=NOW
    )
    assert history[0].content == NOTE_NO_MESSAGE
    assert normalise_content([{"type": "text", "text": "   "}]) == NOTE_NO_MESSAGE


async def test_empty_user_row_becomes_the_no_message_note():
    storage = MemoryStorage()
    history = await build_history(
        [message("1", "user", "")], {}, model_supports_image=True, storage=storage, now=NOW
    )
    assert history[0] == HumanMessage(content=NOTE_NO_MESSAGE)
    assert NOTE_NO_MESSAGE == "[The user attached files without a message.]"
    assert normalise_content([]) == NOTE_NO_MESSAGE
    assert normalise_content([{"type": "text", "text": ""}]) == NOTE_NO_MESSAGE
    history = await build_history(
        [message("2", "user", "text")], {}, model_supports_image=True, storage=storage, now=NOW
    )
    assert history[0].content == "text"


@pytest.mark.parametrize("failure", ["missing", "storage_error"])
async def test_missing_object_becomes_the_unavailable_note(failure, caplog):
    storage = MemoryStorage()
    gone, kept = image_row(storage), image_row(storage)
    if failure == "missing":
        del storage.objects[gone.model_storage_key]
    else:
        storage.fail_upload_keys = set()  # unused; use a failing download below

        original = storage.download_file

        async def flaky(key):
            if key == gone.model_storage_key:
                from app.services.storage import StorageError

                raise StorageError("down")
            return await original(key)

        storage.download_file = flaky
    with caplog.at_level(logging.WARNING):
        history = await build_history(
            [message("1", "user", "look")], {"1": [gone, kept]},
            model_supports_image=True, storage=storage, now=NOW,
        )
    blocks = history[0].content
    assert blocks[1] == {"type": "text", "text": NOTE_UNAVAILABLE}
    assert blocks[2]["type"] == "image"
    assert any(r.levelno == logging.WARNING for r in caplog.records)


async def test_expired_and_deleted_rows_are_notes_without_download():
    storage = MemoryStorage()
    rows = [
        image_row(storage, expires_at=NOW - timedelta(days=1)),
        image_row(storage, deleted_at=NOW),
        image_row(storage, purged_at=NOW),
    ]
    history = await build_history(
        [message("1", "user", "look")], {"1": rows}, model_supports_image=True, storage=storage, now=NOW
    )
    assert history[0].content == "look\n" + "\n".join([NOTE_UNAVAILABLE] * 3)
    assert storage.downloads == []


async def test_no_image_support_replaces_every_image_without_download():
    storage = MemoryStorage()
    rows = [image_row(storage)]
    history = await build_history(
        [message("1", "user", "look")], {"1": rows}, model_supports_image=False, storage=storage, now=NOW
    )
    assert history[0].content == "look\n" + NOTE_NO_IMAGE_SUPPORT
    assert NOTE_NO_IMAGE_SUPPORT == "[An earlier image was removed because this model cannot process images.]"
    assert storage.downloads == []


async def test_downloads_are_bounded_to_four_at_once():
    storage = MemoryStorage()
    rows = [image_row(storage) for _ in range(10)]
    state = {"now": 0, "max": 0}
    original = storage.download_file

    async def slow(key):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        await asyncio.sleep(0.01)
        state["now"] -= 1
        return await original(key)

    storage.download_file = slow
    blocks = await load_image_blocks(storage, rows, now=NOW)
    assert len(blocks) == 10
    assert state["max"] <= 4


async def test_assistant_rows_are_never_given_images():
    storage = MemoryStorage()
    row = image_row(storage)
    history = await build_history(
        [message("1", "assistant", "hello")], {"1": [row]},
        model_supports_image=True, storage=storage, now=NOW,
    )
    assert history == [AIMessage(content="hello")]


def _images(messages):
    return sum(
        1
        for m in messages
        if isinstance(m.content, list)
        for b in m.content
        if b.get("type") == "image"
    )


def _with_image(text="x", data=JPEG):
    return HumanMessage(
        content=[
            {"type": "text", "text": text},
            {"type": "image", "base64": _b64(data), "mime_type": "image/jpeg"},
        ]
    )


def test_fit_replaces_oldest_first_and_stops_when_it_fits(monkeypatch):
    seen = []

    def counter(messages, *, tokens_per_image=85, **kwargs):
        seen.append(tokens_per_image)
        return 100 * _images(messages) + 50

    monkeypatch.setattr(media_history, "count_tokens_approximately", counter)
    messages = [_with_image("a"), _with_image("b"), _with_image("c"), _with_image("new")]
    out = fit_media_to_threshold(messages, 250, tokens_per_image=7)
    assert out[0].content == "a\n" + NOTE_SAVED_SPACE
    assert out[1].content == "b\n" + NOTE_SAVED_SPACE
    assert isinstance(out[2].content, list) and isinstance(out[3].content, list)
    assert set(seen) == {7}
    assert NOTE_SAVED_SPACE == "[An earlier image was removed to save space.]"
    assert _images(messages) == 4  # the inputs are not mutated


def test_fit_never_touches_the_protected_tail(monkeypatch):
    monkeypatch.setattr(media_history, "count_tokens_approximately", lambda m, **k: 10_000)
    messages = [HumanMessage(content="old"), _with_image("new")]
    out = fit_media_to_threshold(messages, 100, tokens_per_image=85)
    assert out == messages


def test_fit_leaves_a_history_without_images_untouched(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("the counter must not run")

    monkeypatch.setattr(media_history, "count_tokens_approximately", fail)
    messages = [HumanMessage(content="a"), AIMessage(content="b"), HumanMessage(content="c")]
    assert fit_media_to_threshold(messages, 1, tokens_per_image=85) == messages


def test_fit_flattens_when_a_message_loses_its_last_image(monkeypatch):
    monkeypatch.setattr(media_history, "count_tokens_approximately", lambda m, **k: 1000 if _images(m) > 1 else 1)
    out = fit_media_to_threshold([_with_image("a"), _with_image("b")], 10, tokens_per_image=85)
    assert out[0].content == "a\n" + NOTE_SAVED_SPACE
    assert isinstance(out[0].content, str)


def test_fit_uses_the_real_counter():
    big = "A" * 100_000
    def block():
        return {"type": "image", "base64": big, "mime_type": "image/jpeg"}

    messages = [HumanMessage(content=[block()]), HumanMessage(content=[block()]), HumanMessage(content=[block()])]
    messages.append(HumanMessage(content="tail"))
    out = fit_media_to_threshold(messages, 2500, tokens_per_image=1000)
    assert _images(out) == 2
    assert out[0].content == NOTE_SAVED_SPACE


def test_compaction_threshold_uses_profile_then_default():
    assert compaction_threshold(SimpleNamespace(compaction_at_tokens=80, context_window=1000)) == 80
    assert compaction_threshold(SimpleNamespace(compaction_at_tokens=0, context_window=1000)) == default_compaction_tokens(1000)


def test_image_token_estimate_override(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "IMAGE_TOKENS_ESTIMATE", 85)
    monkeypatch.setattr(settings, "IMAGE_TOKENS_ESTIMATE_BY_PROVIDER", {"gemini": 258})
    assert image_token_estimate("gemini") == 258
    assert image_token_estimate("openai") == 85


def test_image_block_mime_follows_the_bytes():
    assert image_block(JPEG)["mime_type"] == "image/jpeg"
    assert image_block(PNG)["mime_type"] == "image/png"
    assert image_block(JPEG)["type"] == "image"
