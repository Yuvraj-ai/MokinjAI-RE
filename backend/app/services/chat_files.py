"""Chat file service core (file store spec R8 to R10, R15, R16).

Chat uploads and agent-generated files live in `chat_files`; the bytes live in the
storage backend. Bytes are written before the row so a failed write leaves nothing to
undo, and a failed insert removes the object again.
"""

import hashlib
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.chat_file import ChatFile
from app.models.knowledge import DOCUMENT_STATUS_STORED, Document, FileFolder
from app.schemas.chat_file import ChatFileResponse, PreviewKind
from app.services.file_switches import resolve_file_switches
from app.services.model_inputs import accepts_image
from app.services.file_sniff import (
    CHAT_UPLOAD_MIME_TYPES,
    DOCX,
    PPTX,
    XLSX,
    FileInvalidError,
    FileTypeError,
    is_unsupported_image,
    sniff_family,
    strict_validate,
)
from app.routers.files import _safe_filename
from app.services.image_processing import ImageProcessingFailed, ImageRejected, process_image
from app.services.storage import (
    ObjectNotFoundError,
    StorageError,
    build_chat_upload_key,
    build_chat_upload_model_key,
    build_generated_key,
    build_storage_key,
)
from app.services.uploads import ALLOWED_UPLOAD_MIME_TYPES, enforce_size
from app.utils.errors import (
    AppException,
    BadRequestException,
    ConflictException,
    GoneException,
    NotFoundException,
    UnprocessableException,
)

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
    """Refuse an upload the agent's file switches or its model do not allow.

    The switch is checked before the model, so an agent with the switch off answers
    `media_upload_off` whatever the model accepts. Other categories are unchanged.
    """
    switches = resolve_file_switches(agent)
    if category == "document":
        if not switches.document_upload:
            raise BadRequestException("document_upload_off")
    elif category == "image":
        if not switches.media_upload:
            raise BadRequestException("media_upload_off")
        if not accepts_image(getattr(profile, "input_modalities", None)):
            raise BadRequestException("media_type_not_supported")


async def _remove_quietly(storage, key: str) -> None:
    try:
        await storage.delete_all_versions(key)
    except Exception:
        logger.exception(f"Could not remove stored object {key} after a failed insert")


async def _store_image_upload(
    db: AsyncSession,
    storage,
    *,
    session,
    user_id: str | None,
    filename: str,
    data: bytes,
    mime: str,
    now: datetime | None,
) -> ChatFile:
    """The image branch: size gate, worker, original untouched plus a stripped model copy."""
    settings = get_settings()
    if len(data) > settings.IMAGE_MAX_BYTES:
        raise BadRequestException("file_too_large")
    try:
        processed = await process_image(data)
    except ImageRejected:
        raise UnprocessableException("image_rejected")
    except ImageProcessingFailed:
        raise AppException(status_code=500, detail="The image could not be processed")

    now = now or _now()
    file_id = str(uuid.uuid4())
    key = build_chat_upload_key(session.workspace_id, file_id)
    model_key = build_chat_upload_model_key(session.workspace_id, file_id)
    try:
        await storage.upload_file(key, data, content_type=mime)
    except StorageError:
        logger.exception(f"Storage write failed for workspace {session.workspace_id}")
        raise AppException(status_code=500, detail="The file could not be stored")
    try:
        await storage.upload_file(model_key, processed.model_data, content_type=processed.model_mime)
    except StorageError:
        logger.exception(f"Storage write of the model copy failed for workspace {session.workspace_id}")
        await _remove_quietly(storage, key)
        raise AppException(status_code=500, detail="The file could not be stored")

    row = ChatFile(
        id=file_id,
        workspace_id=session.workspace_id,
        session_id=session.id,
        created_by=user_id,
        origin="chat_upload",
        category="image",
        filename=safe_display_filename(filename, file_id),
        mime_type=mime,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        width=processed.width,
        height=processed.height,
        storage_key=key,
        model_storage_key=model_key,
        expires_at=now + timedelta(days=settings.FILES_EXPIRY_DAYS),
    )
    try:
        db.add(row)
        await db.commit()
    except BaseException:
        try:
            await db.rollback()
        except Exception:
            logger.exception("Rollback failed after a failed chat image insert")
        await _remove_quietly(storage, key)
        await _remove_quietly(storage, model_key)
        raise
    await db.refresh(row)
    return row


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
    try:
        mime = sniff_family(data, CHAT_UPLOAD_MIME_TYPES, filename=filename)
    except FileTypeError:
        # Named only for content the allow-list refuses on purpose (HEIC, AVIF, BMP, TIFF);
        # any other mismatch keeps its `type_mismatch` answer.
        if is_unsupported_image(data):
            raise BadRequestException("image_type_not_supported")
        raise
    category = category_for(mime)
    check_upload_allowed(agent, profile, category)
    if category == "image":
        return await _store_image_upload(
            db, storage, session=session, user_id=user_id, filename=filename, data=data, mime=mime, now=now
        )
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


@dataclass(frozen=True)
class GeneratedFileInput:
    """A file an agent produced. The type is never taken from the caller: it is sniffed."""

    filename: str
    data: bytes


@dataclass
class PersistResult:
    rows: list[ChatFile] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)


_GENERATED_MIME_TYPES = CHAT_UPLOAD_MIME_TYPES | {"application/json"}


async def persist_generated_files(
    db: AsyncSession,
    storage,
    *,
    workspace_id: str,
    session_id: str | None,
    message_id: str | None,
    execution_id: str | None,
    created_by: str | None,
    files: Sequence[GeneratedFileInput],
    now: datetime | None = None,
) -> PersistResult:
    now = now or _now()
    expires_at = now + timedelta(days=get_settings().FILES_EXPIRY_DAYS)
    result = PersistResult()
    keys: list[str] = []
    for item in files:
        try:
            mime = sniff_family(item.data, _GENERATED_MIME_TYPES, filename=item.filename)
            strict_validate(item.data, mime)
        except FileInvalidError:
            result.failed.append((item.filename, "invalid_file"))
            continue
        except FileTypeError:
            result.failed.append((item.filename, "type_not_allowed"))
            continue
        file_id = str(uuid.uuid4())
        key = build_generated_key(workspace_id, file_id)
        try:
            await storage.upload_file(key, item.data, content_type=mime)
        except StorageError:
            logger.exception(f"Generated file write failed for workspace {workspace_id}")
            result.failed.append((item.filename, "storage_error"))
            continue
        keys.append(key)
        result.rows.append(
            ChatFile(
                id=file_id,
                workspace_id=workspace_id,
                session_id=session_id,
                message_id=message_id,
                execution_id=execution_id,
                created_by=created_by,
                origin="generated",
                category=category_for(mime),
                filename=safe_display_filename(item.filename, file_id),
                mime_type=mime,
                size=len(item.data),
                sha256=hashlib.sha256(item.data).hexdigest(),
                storage_key=key,
                expires_at=expires_at,
            )
        )
    if not result.rows:
        return result
    try:
        db.add_all(result.rows)
        await db.commit()
    except BaseException:
        try:
            await db.rollback()
        except Exception:
            logger.exception("Rollback failed after a failed generated file insert")
        for key in keys:
            await _remove_quietly(storage, key)
        raise
    for row in result.rows:
        await db.refresh(row)
    return result


def delivered_payload(rows: Sequence[ChatFile]) -> list[dict]:
    """The `files_delivered` event payload for freshly persisted files."""
    return [
        {
            "id": row.id,
            "filename": row.filename,
            "mime_type": row.mime_type,
            "size": row.size,
            "category": row.category,
            "expires_at": row.expires_at.isoformat(),
        }
        for row in rows
    ]


def _attachment_filters(workspace_id: str, session_id: str, ids: Sequence[str], now: datetime):
    return (
        ChatFile.id.in_(ids),
        ChatFile.workspace_id == workspace_id,
        ChatFile.session_id == session_id,
        ChatFile.origin == "chat_upload",
        ChatFile.deleted_at.is_(None),
        ChatFile.purged_at.is_(None),
        ChatFile.expires_at > now,
        ChatFile.message_id.is_(None),
    )


def check_attachment_ids(ids: Sequence[str]) -> list[str]:
    """Cheap id checks that need no query: duplicates and an absurd count."""
    settings = get_settings()
    listed = list(ids)
    if len(set(listed)) != len(listed) or len(listed) > (
        settings.IMAGE_MAX_PER_MESSAGE + settings.CHAT_DOCUMENT_MAX_PER_MESSAGE
    ):
        raise BadRequestException("too_many_attachments")
    return listed


async def prepare_attachments(
    db: AsyncSession,
    *,
    workspace_id: str,
    session_id: str,
    agent,
    profile,
    ids: Sequence[str],
    now: datetime | None = None,
) -> list[ChatFile]:
    """Read-only pre-check of the files a message names (no lock, no link).

    Order: linking rule (`attachment_not_found`), counts per category
    (`too_many_attachments`), each stored size against its cap (`file_too_large`), then
    the agent's switches and the model (`check_upload_allowed`). Limits are read from
    settings at call time, so a lowered limit also applies to files uploaded earlier.
    """
    unique = check_attachment_ids(ids)
    if not unique:
        return []
    now = now or _now()
    settings = get_settings()
    rows = list(
        (
            await db.execute(
                select(ChatFile)
                .where(*_attachment_filters(workspace_id, session_id, unique, now))
                .order_by(ChatFile.created_at, ChatFile.id)
            )
        )
        .scalars()
        .all()
    )
    if len(rows) != len(unique):
        raise BadRequestException("attachment_not_found")
    images = [row for row in rows if row.category == "image"]
    documents = [row for row in rows if row.category == "document"]
    if len(images) > settings.IMAGE_MAX_PER_MESSAGE or len(documents) > settings.CHAT_DOCUMENT_MAX_PER_MESSAGE:
        raise BadRequestException("too_many_attachments")
    for row in rows:
        cap = settings.IMAGE_MAX_BYTES if row.category == "image" else max_bytes_for(row.mime_type)
        if row.size > cap:
            raise BadRequestException("file_too_large")
    if images:
        check_upload_allowed(agent, profile, "image")
    if documents:
        check_upload_allowed(agent, profile, "document")
    return rows


async def select_stage_candidates(
    db: AsyncSession, session_id: str, *, limit: int, now: datetime | None = None
) -> tuple[list[ChatFile], int]:
    """The session's files worth loading into `/app/data`, newest first, plus how many
    more eligible ones the cap left out.

    Eligible: sent document uploads and generated files (any category) that are not
    deleted, purged or expired. Unsent uploads and image uploads are not candidates.
    """
    now = now or _now()
    eligible = (
        ChatFile.session_id == session_id,
        ChatFile.deleted_at.is_(None),
        ChatFile.purged_at.is_(None),
        ChatFile.expires_at > now,
        or_(
            and_(
                ChatFile.origin == "chat_upload",
                ChatFile.category == "document",
                ChatFile.message_id.is_not(None),
            ),
            ChatFile.origin == "generated",
        ),
    )
    rows = list(
        (
            await db.execute(
                select(ChatFile)
                .where(*eligible)
                .order_by(ChatFile.created_at.desc(), ChatFile.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    total = (await db.execute(select(func.count()).select_from(ChatFile).where(*eligible))).scalar_one()
    return rows, max(int(total) - len(rows), 0)


async def load_history_files(
    db: AsyncSession, session_id: str, user_message_ids: Sequence[str]
) -> dict[str, list[ChatFile]]:
    """Image uploads linked to earlier user messages, in upload order, any status.

    Expired and deleted rows are included on purpose: history shows them as a note.
    """
    if not user_message_ids:
        return {}
    rows = (
        (
            await db.execute(
                select(ChatFile)
                .where(
                    ChatFile.session_id == session_id,
                    ChatFile.message_id.in_(list(user_message_ids)),
                    ChatFile.origin == "chat_upload",
                    ChatFile.category == "image",
                )
                .order_by(ChatFile.created_at, ChatFile.id)
            )
        )
        .scalars()
        .all()
    )
    grouped: dict[str, list[ChatFile]] = {}
    for row in rows:
        grouped.setdefault(row.message_id, []).append(row)
    return grouped


async def link_attachments(
    db: AsyncSession,
    *,
    workspace_id: str,
    session_id: str,
    message_id: str,
    ids: Sequence[str],
    now: datetime | None = None,
) -> list[ChatFile]:
    """Attach unsent uploads of a session to a message; all or nothing, no commit."""
    now = now or _now()
    unique = list(dict.fromkeys(ids))
    if not unique:
        return []
    rows = (
        (
            await db.execute(
                select(ChatFile)
                .where(*_attachment_filters(workspace_id, session_id, unique, now))
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if len(rows) != len(unique):
        raise BadRequestException("attachment_not_found")
    for row in rows:
        row.message_id = message_id
    await db.flush()
    return list(rows)


async def mark_session_files_deleted(
    db: AsyncSession, session_id: str, now: datetime | None = None
) -> int:
    """Hide a session's files and queue their bytes for purge; the caller commits."""
    now = now or _now()
    result = await db.execute(
        update(ChatFile)
        .where(
            ChatFile.session_id == session_id,
            ChatFile.deleted_at.is_(None),
            ChatFile.purged_at.is_(None),
        )
        .values(deleted_at=now, purge_pending=True)
    )
    return result.rowcount or 0


async def chat_file_or_404(db: AsyncSession, workspace_id: str, file_id: str) -> ChatFile:
    row = (
        await db.execute(
            select(ChatFile).where(ChatFile.id == file_id, ChatFile.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundException("File")
    return row


def require_active(row: ChatFile, now: datetime | None = None) -> None:
    if file_status(row, now or _now()) != "active":
        raise GoneException()


async def save_to_library(
    db: AsyncSession,
    storage,
    *,
    file: ChatFile,
    folder_id: str | None,
    name: str | None,
    user_id: str,
) -> Document:
    """Copy a chat file into the workspace library with a server-side copy (spec R14).

    No bytes pass through the API. The library file is permanent; the source keeps its
    own expiry. Sniffing is not repeated: the stored type was detected on the way in.
    """
    require_active(file)
    chosen = file.filename if name is None else name.strip()
    if not chosen:
        raise BadRequestException("name_required")
    if file.mime_type not in ALLOWED_UPLOAD_MIME_TYPES:
        raise BadRequestException("type_not_allowed_in_library")
    enforce_size(file.size)
    if folder_id is not None:
        found = (
            await db.execute(
                select(FileFolder.id).where(
                    FileFolder.id == folder_id, FileFolder.workspace_id == file.workspace_id
                )
            )
        ).scalar_one_or_none()
        if found is None:
            raise NotFoundException("Folder")

    document_id = str(uuid.uuid4())
    filename = _safe_filename(chosen, document_id)
    folder_match = (
        Document.folder_id.is_(None) if folder_id is None else Document.folder_id == folder_id
    )
    taken = (
        await db.execute(
            select(Document.id).where(
                Document.workspace_id == file.workspace_id,
                folder_match,
                func.lower(Document.filename) == filename.lower(),
            )
        )
    ).first()
    if taken is not None:
        raise ConflictException("name_taken")

    key = build_storage_key(file.workspace_id, document_id)
    try:
        await storage.copy_file(file.storage_key, key)
    except ObjectNotFoundError:
        logger.error(f"Chat file {file.id} has no stored object at {file.storage_key!r}")
        raise NotFoundException("Stored file")
    except StorageError:
        logger.exception(f"Storage copy failed for chat file {file.id}")
        raise AppException(status_code=500, detail="The file could not be stored")

    document = Document(
        id=document_id,
        workspace_id=file.workspace_id,
        folder_id=folder_id,
        filename=filename,
        file_url=key,
        file_size=file.size,
        mime_type=file.mime_type,
        content=None,
        metadata_={
            "original_filename": file.filename,
            "uploaded_by": user_id,
            "declared_content_type": file.mime_type,
            "storage_backend": storage.name,
            "saved_from_chat_file": file.id,
        },
        status=DOCUMENT_STATUS_STORED,
    )
    try:
        db.add(document)
        await db.commit()
    except BaseException:
        try:
            await db.rollback()
        except Exception:
            logger.exception("Rollback failed after a failed library insert")
        await _remove_quietly(storage, key)
        raise
    await db.refresh(document)
    return document

