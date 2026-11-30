"""Preview building for allow-listed file types (file store spec R13)."""

import asyncio
import json
import logging

from app.config import get_settings
from app.services.limited_worker import WorkerFailed, WorkerLimits, run_worker
from app.services.sandbox.fileops import FileOpsError, zip_precheck

logger = logging.getLogger(__name__)
settings = get_settings()

CSV_MIME = "text/csv"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_WORKER_MODULE = "app.services.workers.table_preview"

_SEMAPHORE = asyncio.Semaphore(settings.PREVIEW_WORKER_CONCURRENCY)


class PreviewRejected(Exception):
    """The file is invalid or too heavy to preview (router: 422)."""


class PreviewFailed(Exception):
    """The worker crashed (router: 500)."""


class PreviewBusy(Exception):
    """No worker slot became free in time (router: 503)."""


async def build_table_preview(data: bytes, mime_type: str) -> dict:
    if mime_type == XLSX_MIME:
        mode = "xlsx"
        try:
            zip_precheck(data)
        except FileOpsError as exc:
            raise PreviewRejected(str(exc)) from exc
    elif mime_type == CSV_MIME:
        mode = "csv"
    else:
        raise PreviewRejected("not a table type")

    limits = WorkerLimits(
        cpu_seconds=settings.PREVIEW_WORKER_CPU_SECONDS,
        memory_mb=settings.PREVIEW_WORKER_MEMORY_MB,
        wall_seconds=settings.PREVIEW_WORKER_WALL_SECONDS,
        max_output_bytes=settings.PREVIEW_WORKER_MAX_OUTPUT_BYTES,
    )
    args = [
        "--mode", mode,
        "--rows", str(settings.PREVIEW_TABLE_MAX_ROWS),
        "--columns", str(settings.PREVIEW_TABLE_MAX_COLUMNS),
        "--sheets", str(settings.PREVIEW_TABLE_MAX_SHEETS),
    ]
    try:
        await asyncio.wait_for(_SEMAPHORE.acquire(), timeout=settings.PREVIEW_WORKER_WALL_SECONDS)
    except asyncio.TimeoutError as exc:
        raise PreviewBusy("preview workers are busy") from exc
    try:
        out = await run_worker(_WORKER_MODULE, data, limits, args)
    except WorkerFailed as exc:
        if exc.kind == "limit":
            raise PreviewRejected(exc.detail) from exc
        logger.error("Table preview worker crashed: %s", exc.detail)
        raise PreviewFailed(exc.detail) from exc
    finally:
        _SEMAPHORE.release()

    try:
        result = json.loads(out)
    except ValueError as exc:
        logger.error("Table preview worker returned invalid JSON")
        raise PreviewFailed("invalid worker output") from exc
    if not result.get("ok"):
        raise PreviewRejected(str(result.get("error", "invalid")))
    return {"sheets": result["sheets"], "note": result.get("note")}
