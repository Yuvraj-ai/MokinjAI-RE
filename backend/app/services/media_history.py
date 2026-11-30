"""Images in the conversation: blocks for the model, history rebuild, replacement near the limit.

Chat image upload spec R8 to R10. Pure helpers plus bounded storage reads; no database.
Stored `ChatMessage.content` is never edited: the notes below exist on the model side only.
"""

import asyncio
import base64
import logging
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.messages.utils import count_tokens_approximately

from app.config import get_settings
from app.services.chat_files import file_status
from app.services.model_profiles import default_compaction_tokens
from app.services.sandbox.fileops.kinds import content_family
from app.services.storage import ObjectNotFoundError, StorageError

logger = logging.getLogger(__name__)

NOTE_UNAVAILABLE = "[An earlier image is no longer available.]"
NOTE_NO_IMAGE_SUPPORT = "[An earlier image was removed because this model cannot process images.]"
NOTE_SAVED_SPACE = "[An earlier image was removed to save space.]"
NOTE_NO_MESSAGE = "[The user attached files without a message.]"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def compaction_threshold(profile) -> int:
    configured = getattr(profile, "compaction_at_tokens", 0) or 0
    if configured > 0:
        return int(configured)
    return default_compaction_tokens(int(getattr(profile, "context_window", 0) or 0))


def image_token_estimate(provider: str) -> int:
    settings = get_settings()
    return settings.IMAGE_TOKENS_ESTIMATE_BY_PROVIDER.get(provider, settings.IMAGE_TOKENS_ESTIMATE)


def image_block(data: bytes) -> dict:
    mime = "image/png" if content_family(data) == "png" else "image/jpeg"
    return {"type": "image", "base64": base64.b64encode(data).decode("ascii"), "mime_type": mime}


def _text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def _is_image(block: object) -> bool:
    return isinstance(block, dict) and block.get("type") == "image"


def normalise_content(blocks: list[dict]) -> str | list[dict]:
    """Drop blank text blocks; all-text content flattens to one string, never an empty one."""
    kept = [b for b in blocks if _is_image(b) or str(b.get("text", "")).strip()]
    if any(_is_image(b) for b in kept):
        return kept
    text = "\n".join(str(b.get("text", "")) for b in kept)
    return text if text.strip() else NOTE_NO_MESSAGE


async def load_image_blocks(
    storage,
    rows: Sequence,
    *,
    now: datetime | None = None,
    concurrency: int = 4,
) -> list[dict]:
    """One block per row, order kept: the image, or the unavailable note."""
    now = now or _now()
    gate = asyncio.Semaphore(concurrency)

    async def one(row) -> dict:
        if file_status(row, now) != "active" or not row.model_storage_key:
            return _text_block(NOTE_UNAVAILABLE)
        async with gate:
            try:
                data = await storage.download_file(row.model_storage_key)
            except (ObjectNotFoundError, StorageError):
                logger.warning("Image %s has no readable model copy; sending a note instead", row.id)
                return _text_block(NOTE_UNAVAILABLE)
        return image_block(data)

    return list(await asyncio.gather(*(one(row) for row in rows)))


async def build_history(
    rows: Sequence,
    files_by_message: Mapping[str, Sequence],
    *,
    model_supports_image: bool,
    storage,
    now: datetime | None = None,
) -> list[BaseMessage]:
    """Rebuild the earlier turns as messages; user turns with images become blocks."""
    messages: list[BaseMessage] = []
    for row in rows:
        if row.role != "user":
            messages.append(AIMessage(content=row.content))
            continue
        images = [f for f in files_by_message.get(row.id, ()) if f.category == "image"]
        if not images:
            content = row.content if row.content.strip() else NOTE_NO_MESSAGE
            messages.append(HumanMessage(content=content))
            continue
        blocks = [_text_block(row.content)] if row.content.strip() else []
        if model_supports_image:
            blocks += await load_image_blocks(storage, images, now=now)
        else:
            blocks += [_text_block(NOTE_NO_IMAGE_SUPPORT) for _ in images]
        messages.append(HumanMessage(content=normalise_content(blocks)))
    return messages


def _replace_oldest_image(messages: list[BaseMessage], protected_from: int) -> bool:
    for index in range(protected_from):
        content = messages[index].content
        if not isinstance(content, list):
            continue
        for position, block in enumerate(content):
            if _is_image(block):
                swapped = list(content)
                swapped[position] = _text_block(NOTE_SAVED_SPACE)
                messages[index] = messages[index].model_copy(
                    update={"content": normalise_content(swapped)}
                )
                return True
    return False


def fit_media_to_threshold(
    messages: list[BaseMessage],
    threshold_tokens: int,
    *,
    tokens_per_image: int,
    protected_tail: int = 1,
) -> list[BaseMessage]:
    """Replace the oldest images with a note until the history fits the threshold.

    The last `protected_tail` messages (the new turn) are never touched. If only
    protected images remain the list is returned as is and the provider answers.
    """
    result = list(messages)
    protected_from = max(0, len(result) - protected_tail)
    while True:
        has_candidate = any(
            isinstance(m.content, list) and any(_is_image(b) for b in m.content)
            for m in result[:protected_from]
        )
        if not has_candidate:
            return result
        if count_tokens_approximately(result, tokens_per_image=tokens_per_image) <= threshold_tokens:
            return result
        _replace_oldest_image(result, protected_from)
