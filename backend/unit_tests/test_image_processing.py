"""process_image: the host wrapper around the image worker."""
import asyncio
import json
import os
import struct
import time

import pytest

from app.config import get_settings
from app.services import image_processing, limited_worker
from app.services.image_processing import (
    ImageProcessingFailed,
    ImageRejected,
    process_image,
)
from app.services.limited_worker import WorkerFailed, WorkerLimits
from unit_tests.image_samples import big_rgb_png, bomb_png, real_png, truncated_jpeg


def _frame(header: dict, body: bytes = b"") -> bytes:
    raw = json.dumps(header).encode()
    return struct.pack(">I", len(raw)) + raw + body


OK_HEADER = {
    "ok": True,
    "width": 5,
    "height": 4,
    "model_width": 5,
    "model_height": 4,
    "mime_type": "image/jpeg",
}


async def test_success_returns_the_model_copy():
    result = await process_image(real_png(100, 80))
    assert result.width == 100
    assert result.model_mime == "image/jpeg"
    assert result.model_data.startswith(b"\xff\xd8")


async def test_rejected_header_raises_image_rejected_with_reason():
    with pytest.raises(ImageRejected) as exc:
        await process_image(bomb_png(7000, 7000))
    assert exc.value.reason == "pixel_cap"
    with pytest.raises(ImageRejected) as exc:
        await process_image(truncated_jpeg())
    assert exc.value.reason == "corrupt"


def _patch_worker(monkeypatch, behaviour):
    async def fake(module, payload, limits, args=()):
        return await behaviour(module, payload, limits, list(args))

    monkeypatch.setattr(image_processing, "run_worker", fake)


async def test_limit_failure_is_a_rejection(monkeypatch):
    async def behaviour(*_):
        raise WorkerFailed("limit", "exit code -24")

    _patch_worker(monkeypatch, behaviour)
    with pytest.raises(ImageRejected) as exc:
        await process_image(b"x")
    assert exc.value.reason == "limit"


async def test_crash_failure_is_processing_failed(monkeypatch):
    async def behaviour(*_):
        raise WorkerFailed("crash", "exit code 1")

    _patch_worker(monkeypatch, behaviour)
    with pytest.raises(ImageProcessingFailed):
        await process_image(b"x")


@pytest.mark.parametrize("frame", [b"\x00\x00", b"\x00\x00\x00\x05abc", b"\x00\x00\x00\x02[]"])
async def test_unparsable_frame_is_processing_failed(monkeypatch, frame):
    async def behaviour(*_):
        return frame

    _patch_worker(monkeypatch, behaviour)
    with pytest.raises(ImageProcessingFailed):
        await process_image(b"x")


async def test_the_limits_come_from_settings(monkeypatch):
    settings = get_settings()
    for name, value in {
        "IMAGE_WORKER_CPU_SECONDS": 3,
        "IMAGE_WORKER_MEMORY_MB": 300,
        "IMAGE_WORKER_WALL_SECONDS": 7.0,
        "IMAGE_WORKER_MAX_OUTPUT_BYTES": 1000,
        "IMAGE_MAX_PIXELS": 123,
        "IMAGE_MODEL_MAX_SIDE": 45,
    }.items():
        monkeypatch.setattr(settings, name, value)
    seen = {}

    async def behaviour(module, payload, limits, args):
        seen["limits"] = limits
        seen["args"] = args
        return _frame(OK_HEADER, b"jpg")

    _patch_worker(monkeypatch, behaviour)
    await process_image(b"x")
    assert seen["limits"] == WorkerLimits(3, 300, 7.0, 1000)
    assert seen["args"] == ["123", "45"]


async def test_worker_concurrency_is_capped(monkeypatch):
    monkeypatch.setattr(image_processing, "_slots", asyncio.Semaphore(2))
    state = {"now": 0, "max": 0}

    async def behaviour(*_):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        await asyncio.sleep(0.05)
        state["now"] -= 1
        return _frame(OK_HEADER, b"jpg")

    _patch_worker(monkeypatch, behaviour)
    results = await asyncio.gather(*[process_image(real_png()) for _ in range(6)])
    assert state["max"] == 2
    assert len(results) == 6


def _no_process_running(marker: str) -> bool:
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                if marker.encode() in fh.read():
                    return False
        except OSError:
            continue
    return True


async def test_wall_clock_limit_kills_the_worker_and_rejects(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(image_processing, "WORKER_MODULE", "unit_tests.image_probe_sleep")
    monkeypatch.setattr(settings, "IMAGE_WORKER_WALL_SECONDS", 0.5)
    with pytest.raises(ImageRejected) as exc:
        await process_image(b"x")
    assert exc.value.reason == "limit"
    assert _no_process_running("image_probe_sleep")


async def test_cpu_limit_kills_the_worker_and_rejects(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(image_processing, "WORKER_MODULE", "unit_tests.image_probe_spin")
    monkeypatch.setattr(settings, "IMAGE_WORKER_CPU_SECONDS", 1)
    monkeypatch.setattr(settings, "IMAGE_WORKER_WALL_SECONDS", 30.0)
    started = time.monotonic()
    with pytest.raises(ImageRejected) as exc:
        await process_image(b"x")
    assert exc.value.reason == "limit"
    assert time.monotonic() - started < 10


async def test_a_real_memory_limit_kills_the_worker_and_rejects(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "IMAGE_WORKER_MEMORY_MB", 300)
    monkeypatch.setattr(settings, "IMAGE_MAX_PIXELS", 500_000_000)
    with pytest.raises(ImageRejected) as exc:
        await process_image(big_rgb_png(12000, 12000))
    assert exc.value.reason == "limit"


def test_worker_environment_has_no_application_secret():
    env = limited_worker._minimal_env(WorkerLimits(1, 1, 1.0, 1))
    for key in env:
        assert not key.startswith(("JWT", "LLM_ENCRYPTION", "DATABASE", "STORAGE")), key
