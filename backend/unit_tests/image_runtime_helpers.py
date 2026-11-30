"""Shared helpers for the stream_turn image tests (a helper, no tests)."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.chat import ChatMessage
from app.models.chat_file import ChatFile
from unit_tests.image_samples import real_jpeg

IMAGE_FILES = {"media_upload": ["image"], "document_upload": True, "document_output": False}
IMAGE_PROFILE = {"input_modalities": ["text", "image"]}
FUTURE = datetime.now(timezone.utc) + timedelta(days=30)


async def add_chat_file(
    db,
    storage,
    workspace_id,
    session_id,
    *,
    category="image",
    mime="image/png",
    data: bytes | None = None,
    model_data: bytes | None = None,
    put_objects=True,
    **overrides,
) -> ChatFile:
    """A chat_files row plus its objects in the memory storage."""
    file_id = str(uuid.uuid4())
    key = f"chat-uploads/{workspace_id}/{file_id}"
    model_key = f"{key}.model" if category == "image" else None
    values = dict(
        id=file_id,
        workspace_id=workspace_id,
        session_id=session_id,
        origin="chat_upload",
        category=category,
        filename=f"{file_id[:6]}.{'png' if category == 'image' else 'csv'}",
        mime_type=mime if category == "image" else "text/csv",
        size=100,
        sha256="0" * 64,
        width=10 if category == "image" else None,
        height=10 if category == "image" else None,
        storage_key=key,
        model_storage_key=model_key,
        expires_at=FUTURE,
    )
    values.update(overrides)
    row = ChatFile(**values)
    db.add(row)
    await db.commit()
    if put_objects:
        storage.objects[row.storage_key] = data if data is not None else (b"orig" if category == "image" else b"a,b\n1,2\n")
        if row.model_storage_key:
            storage.objects[row.model_storage_key] = model_data if model_data is not None else real_jpeg(8, 8)
    return row


async def user_messages(db, session_id):
    return list(
        (
            await db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "user")
                .order_by(ChatMessage.seq)
            )
        ).scalars()
    )


async def all_messages(db, session_id):
    return list(
        (
            await db.execute(
                select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.seq)
            )
        ).scalars()
    )


async def reload(db, row):
    await db.refresh(row)
    return row


def use_storage(monkeypatch, storage):
    monkeypatch.setattr("app.services.agent_runtime.get_storage", lambda: storage)
