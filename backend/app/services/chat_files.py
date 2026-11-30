"""Chat file service core (file store spec R8 to R10, R15, R16).

Chat uploads and agent-generated files live in `chat_files`; the bytes live in the
storage backend. Bytes are written before the row so a failed write leaves nothing to
undo, and a failed insert removes the object again.
"""

import hashlib
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.chat_file import ChatFile
from app.schemas.chat_file import ChatFileResponse, PreviewKind
from app.services.file_sniff import (
    CHAT_UPLOAD_MIME_TYPES,
    DOCX,
    PPTX,
    XLSX,
    sniff_family,
    strict_validate,
)
from app.services.storage import StorageError, build_chat_upload_key
from app.utils.errors import AppException, BadRequestException

logger = logging.getLogger(__name__)

_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
_DOCUMENT_TYPES = frozenset(
    {DOCX, XLSX, PPTX, "application/pdf", "text/csv", "text/plain", "text/markdown", "application/json"}
)
_OOXML_TYPES = frozenset({DOCX, XLSX, PPTX})
_TEXT_PREVIEW_TYPES = frozenset({"text/plain", "text/markdown", "application/json"})
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def category_for(mime: str) -> Literal["image", "document", "other"]:
    if mime in _IMAGE_TYPES:
        return "image"
    if mime in _DOCUMENT_TYPES:
        return "document"
    return "other"


def preview_kind_for(mime: str) -> PreviewKind | None:
    if mime in _IMAGE_TYPES:
        return "image"
    if mime == "application/pdf":
        return "pdf"
    if mime in _TEXT_PREVIEW_TYPES:
        return "text"
    if mime in {"text/csv", XLSX}:
        return "table"
    return None


def file_status(row: ChatFile, now: datetime) -> Literal["active", "expired", "deleted"]:
    if row.deleted_at is not None:
        return "deleted"
    if row.purged_at is not None or row.expires_at <= now:
        return "expired"
    return "active"


def to_response(row: ChatFile, now: datetime | None = None) -> ChatFileResponse:
    now = now or _now()
    return ChatFileResponse(
        id=row.id,
        filename=row.filename,
        mime_type=row.mime_type,
        size=row.size,
        category=row.category,
        width=row.width,
        height=row.height,
        origin=row.origin,
        created_at=row.created_at,
        expires_at=row.expires_at,
        status=file_status(row, now),
        previewable=preview_kind_for(row.mime_type),
    )


def safe_display_filename(raw: str | None, fallback: str) -> str:
    """The client's filename with path components and control characters removed."""
    name = Path(raw.replace("\\", "/")).name if raw else ""
    name = _CONTROL_CHARS.sub("", name).strip()
    return name[:255] or fallback


def max_bytes_for(mime: str) -> int:
    settings = get_settings()
    if mime in _OOXML_TYPES:
        return settings.CHAT_DOCUMENT_MAX_BYTES_OOXML
    if mime == "application/pdf":
        return settings.CHAT_DOCUMENT_MAX_BYTES_PDF
    return settings.CHAT_DOCUMENT_MAX_BYTES_TEXT


def chat_upload_ceiling() -> int:
    settings = get_settings()
    return max(
        settings.CHAT_DOCUMENT_MAX_BYTES_OOXML,
        settings.CHAT_DOCUMENT_MAX_BYTES_PDF,
        settings.CHAT_DOCUMENT_MAX_BYTES_TEXT,
    )


def check_upload_allowed(agent, profile, category: str) -> None:
    """Seam for area h: decide whether this agent accepts this category of upload."""
    return None


async def _remove_quietly(storage, key: str) -> None:
    try:
        await storage.delete_all_versions(key)
    except Exception:
        logger.exception(f"Could not remove stored object {key} after a failed insert")


async def store_chat_upload(
    db: AsyncSession,
    storage,
    *,
    session,
    agent,
    profile,
    user_id: str | None,
    filename: str,
    data: bytes,
    now: datetime | None = None,
) -> ChatFile:
    if not data:
        raise BadRequestException("The uploaded file is empty")
    mime = sniff_family(data, CHAT_UPLOAD_MIME_TYPES, filename=filename)
    category = category_for(mime)
    check_upload_allowed(agent, profile, category)
    if category == "image":
        # Image input arrives with area i.
        raise BadRequestException("media_type_not_supported")
    if len(data) > max_bytes_for(mime):
        raise BadRequestException("file_too_large")
    strict_validate(data, mime)

    now = now or _now()
    file_id = str(uuid.uuid4())
    key = build_chat_upload_key(session.workspace_id, file_id)
    try:
        await storage.upload_file(key, data, content_type=mime)
    except StorageError:
        logger.exception(f"Storage write failed for workspace {session.workspace_id}")
        raise AppException(status_code=500, detail="The file could not be stored")

    row = ChatFile(
        id=file_id,
        workspace_id=session.workspace_id,
        session_id=session.id,
        created_by=user_id,
        origin="chat_upload",
        category=category,
        filename=safe_display_filename(filename, file_id),
        mime_type=mime,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        storage_key=key,
        expires_at=now + timedelta(days=get_settings().FILES_EXPIRY_DAYS),
    )
    try:
        db.add(row)
        await db.commit()
    except BaseException:
        try:
            await db.rollback()
        except Exception:
            logger.exception("Rollback failed after a failed chat file insert")
        await _remove_quietly(storage, key)
        raise
    await db.refresh(row)
    return row
