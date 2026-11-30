"""Host wrapper around the image worker (chat image upload spec R3)."""

import asyncio
import json
import logging
import struct
from dataclasses import dataclass

from app.config import get_settings
from app.services.limited_worker import WorkerFailed, WorkerLimits, run_worker

logger = logging.getLogger(__name__)

WORKER_MODULE = "app.services.image_worker"

# At most this many image workers run at once in this process; waiting counts against
# the request, not against a worker's wall clock.
_slots = asyncio.Semaphore(get_settings().IMAGE_WORKER_CONCURRENCY)


@dataclass(frozen=True)
class ProcessedImage:
    width: int
    height: int
    model_data: bytes
    model_mime: str
    model_width: int
    model_height: int


class ImageRejected(Exception):
    """The image is not acceptable (pixel cap, format, corrupt, or a worker limit)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ImageProcessingFailed(Exception):
    """The worker crashed or answered nonsense; the file may be fine."""


def _parse_frame(frame: bytes) -> tuple[dict, bytes]:
    if len(frame) < 4:
        raise ImageProcessingFailed("worker frame too short")
    (length,) = struct.unpack(">I", frame[:4])
    if 4 + length > len(frame):
        raise ImageProcessingFailed("worker frame length exceeds the buffer")
    try:
        header = json.loads(frame[4 : 4 + length].decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ImageProcessingFailed("worker header is not JSON") from exc
    if not isinstance(header, dict) or not isinstance(header.get("ok"), bool):
        raise ImageProcessingFailed("worker header has no ok flag")
    return header, frame[4 + length :]


async def process_image(data: bytes) -> ProcessedImage:
    settings = get_settings()
    limits = WorkerLimits(
        cpu_seconds=settings.IMAGE_WORKER_CPU_SECONDS,
        memory_mb=settings.IMAGE_WORKER_MEMORY_MB,
        wall_seconds=settings.IMAGE_WORKER_WALL_SECONDS,
        max_output_bytes=settings.IMAGE_WORKER_MAX_OUTPUT_BYTES,
    )
    args = [str(settings.IMAGE_MAX_PIXELS), str(settings.IMAGE_MODEL_MAX_SIDE)]
    try:
        async with _slots:
            frame = await run_worker(WORKER_MODULE, data, limits, args)
    except WorkerFailed as exc:
        if exc.kind == "limit":
            logger.warning("image rejected: worker limit (%s)", exc.detail)
            raise ImageRejected("limit") from exc
        logger.error("image worker crashed: %s", exc.detail)
        raise ImageProcessingFailed(exc.detail) from exc
    try:
        header, model = _parse_frame(frame)
    except ImageProcessingFailed:
        logger.exception("image worker answered an unreadable frame")
        raise
    if not header["ok"]:
        reason = str(header.get("reason") or "format")
        logger.warning("image rejected: %s", reason)
        raise ImageRejected(reason)
    try:
        return ProcessedImage(
            width=int(header["width"]),
            height=int(header["height"]),
            model_data=model,
            model_mime=str(header["mime_type"]),
            model_width=int(header["model_width"]),
            model_height=int(header["model_height"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        logger.exception("image worker header is incomplete")
        raise ImageProcessingFailed("worker header is incomplete") from exc
