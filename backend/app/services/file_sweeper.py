"""Sweeper for expired chat files and pending purges (file store spec R16).

Step 1 marks expired rows pending. Step 2 deletes every stored version of each pending
chat file. Step 3 does the same for `storage_purges` rows (library deletes and rollbacks).
Every step is idempotent: a row stays pending until all its keys are gone, so a sweep
that dies half-way is simply repeated. The row is only locked (`FOR UPDATE SKIP LOCKED`)
while its own storage calls run, one row per transaction, so a second sweep skips it and
nothing else waits on a bulk lock across a storage round trip.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import async_session
from app.models.chat_file import ChatFile
from app.models.storage_purge import StoragePurge
from app.services.storage import StorageBackend, StorageError, get_storage

logger = logging.getLogger(__name__)

# From this attempt on a failing purge is logged as an error rather than a warning.
_ERROR_FROM_ATTEMPT = 5


@dataclass
class SweepResult:
    marked_expired: int = 0
    files_purged: int = 0
    files_failed: int = 0
    library_purged: int = 0
    library_failed: int = 0


def _record_failure(row: ChatFile | StoragePurge, error: StorageError, what: str) -> None:
    row.purge_attempts += 1
    row.last_purge_error = str(error)[:2000]
    log = logger.error if row.purge_attempts >= _ERROR_FROM_ATTEMPT else logger.warning
    log("Purge of %s %s failed (attempt %d): %s", what, row.id, row.purge_attempts, error)


async def _purge_rows(
    db: AsyncSession, storage: StorageBackend, now: datetime, batch: int, model, pending, keys_of, what
) -> tuple[int, int]:
    """Purge up to `batch` pending rows, one transaction per row. Returns (purged, failed)."""
    purged = failed = 0
    seen: set[str] = set()
    for _ in range(batch):
        query = (
            select(model)
            .where(*pending)
            .order_by(model.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if seen:
            query = query.where(model.id.not_in(seen))
        row = (await db.execute(query)).scalar_one_or_none()
        if row is None:
            break
        seen.add(row.id)
        try:
            for key in keys_of(row):
                await storage.delete_all_versions(key)
        except StorageError as error:
            _record_failure(row, error, what)
            failed += 1
        else:
            row.purged_at = now
            if isinstance(row, ChatFile):
                row.purge_pending = False
            purged += 1
        await db.commit()
    return purged, failed


async def run_sweep(
    db: AsyncSession, storage: StorageBackend, now: datetime, batch: int
) -> SweepResult:
    result = SweepResult()

    expired = await db.execute(
        update(ChatFile)
        .where(
            ChatFile.expires_at <= now,
            ChatFile.purged_at.is_(None),
            ChatFile.purge_pending.is_(False),
        )
        .values(purge_pending=True)
    )
    result.marked_expired = expired.rowcount or 0
    await db.commit()

    result.files_purged, result.files_failed = await _purge_rows(
        db,
        storage,
        now,
        batch,
        ChatFile,
        (ChatFile.purge_pending.is_(True), ChatFile.purged_at.is_(None)),
        lambda row: [k for k in (row.storage_key, row.model_storage_key) if k],
        "chat file",
    )
    result.library_purged, result.library_failed = await _purge_rows(
        db,
        storage,
        now,
        batch,
        StoragePurge,
        (StoragePurge.purged_at.is_(None),),
        lambda row: [row.storage_key],
        "storage key",
    )
    return result


async def sweep_once(storage: StorageBackend | None = None) -> SweepResult:
    """One sweep on its own session, using the configured storage unless one is given."""
    storage = storage or get_storage()
    batch = get_settings().FILES_SWEEP_BATCH
    async with async_session() as db:
        return await run_sweep(db, storage, datetime.now(timezone.utc), batch)


async def purge_in_background(storage: StorageBackend | None = None) -> None:
    """A sweep for a request's background task: never raises, the sweeper retries later."""
    try:
        await sweep_once(storage)
    except Exception:
        logger.exception("Background purge failed")


async def file_sweep_loop(
    interval_seconds: float, *, iterations: int | None = None, sleep=asyncio.sleep
) -> None:
    """Sweep, then sleep. A failure in one iteration is logged and the loop continues."""
    count = 0
    while iterations is None or count < iterations:
        try:
            result = await sweep_once()
        except Exception:
            logger.exception("File sweep failed")
        else:
            if any(vars(result).values()):
                logger.info("File sweep: %s", result)
        count += 1
        await sleep(interval_seconds)
