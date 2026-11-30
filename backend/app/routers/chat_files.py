"""Chat files: metadata, download, preview and delete (file store spec R11, R12).

The bytes are served by the backend, never by a public bucket URL. Every file response
is non-cacheable, `nosniff`, and an attachment unless the type is on the preview
allow-list. Text-like previews are plain text under `Content-Security-Policy: sandbox`.
"""

from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.middleware.auth import get_current_user
from app.logging import logger
from app.middleware.rbac import require_workspace_role
from app.models.chat_file import ChatFile
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.routers.files import _file_item, _header_safe_filename
from app.schemas.chat_file import ChatFileResponse, SaveToLibraryRequest
from app.schemas.file import FileItem
from app.services.chat_files import (
    chat_file_or_404,
    preview_kind_for,
    require_active,
    save_to_library,
    to_response,
)
from app.services.file_previews import (
    PreviewBusy,
    PreviewFailed,
    PreviewRejected,
    build_table_preview,
)
from app.services.file_sweeper import purge_in_background
from app.services.storage import ObjectNotFoundError, StorageError, get_storage
from app.utils.errors import AppException, NotFoundException

router = APIRouter()


def file_headers(row: ChatFile, *, inline: bool) -> dict[str, str]:
    """Headers every file response carries."""
    ascii_name = _header_safe_filename(row.filename or row.id)
    star_name = quote(row.filename or row.id, safe="")
    kind = "inline" if inline else "attachment"
    return {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Content-Disposition": f'{kind}; filename="{ascii_name}"; filename*=UTF-8\'\'{star_name}',
    }


async def _active_file(db: AsyncSession, workspace_id: str, file_id: str) -> ChatFile:
    row = await chat_file_or_404(db, workspace_id, file_id)
    require_active(row)
    return row


async def _read_bytes(row: ChatFile) -> bytes:
    try:
        return await get_storage().download_file(row.storage_key)
    except ObjectNotFoundError:
        logger.error(f"Chat file {row.id} has no stored object at {row.storage_key!r}")
        raise NotFoundException("Stored file")
    except StorageError:
        logger.exception(f"Storage read failed for chat file {row.id}")
        raise AppException(status_code=500, detail="The file could not be read")


@router.get("/{file_id}", response_model=ChatFileResponse)
async def get_chat_file(
    workspace_id: str,
    file_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    row = await chat_file_or_404(db, workspace_id, file_id)
    return to_response(row, datetime.now(timezone.utc))


@router.get("/{file_id}/download")
async def download_chat_file(
    workspace_id: str,
    file_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    row = await _active_file(db, workspace_id, file_id)
    data = await _read_bytes(row)
    return Response(content=data, media_type=row.mime_type, headers=file_headers(row, inline=False))


@router.get("/{file_id}/preview")
async def preview_chat_file(
    workspace_id: str,
    file_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    row = await _active_file(db, workspace_id, file_id)
    kind = preview_kind_for(row.mime_type)
    if kind is None:
        raise AppException(status_code=415, detail="preview_not_available")
    data = await _read_bytes(row)

    if kind == "table":
        try:
            table = await build_table_preview(data, row.mime_type)
        except PreviewRejected:
            raise AppException(status_code=422, detail="preview_failed")
        except PreviewBusy:
            raise AppException(status_code=503, detail="preview_busy")
        except PreviewFailed:
            logger.error(f"Table preview failed for chat file {row.id}")
            raise AppException(status_code=500, detail="The preview could not be built")
        headers = file_headers(row, inline=True)
        headers.pop("Content-Disposition")
        return JSONResponse(table, headers=headers)

    headers = file_headers(row, inline=True)
    if kind == "text":
        headers["Content-Security-Policy"] = "sandbox"
        return Response(content=data, media_type="text/plain; charset=utf-8", headers=headers)
    return Response(content=data, media_type=row.mime_type, headers=headers)


@router.delete("/{file_id}")
async def delete_chat_file(
    workspace_id: str,
    file_id: str,
    background: BackgroundTasks,
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    row = await _active_file(db, workspace_id, file_id)
    row.deleted_at = datetime.now(timezone.utc)
    row.purge_pending = True
    await db.commit()
    background.add_task(purge_in_background, get_storage())
    return {"success": True}


@router.post("/{file_id}/save-to-library", response_model=FileItem, status_code=201)
async def save_chat_file_to_library(
    workspace_id: str,
    file_id: str,
    body: SaveToLibraryRequest,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    row = await chat_file_or_404(db, workspace_id, file_id)
    document = await save_to_library(
        db,
        get_storage(),
        file=row,
        folder_id=body.folder_id,
        name=body.name,
        user_id=current_user.id,
    )
    return _file_item(document, 0)
