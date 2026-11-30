"""Settings, pins and the 422 exception for the chat image upload path."""
import re
from pathlib import Path

from app.config import Settings
from app.utils.errors import UnprocessableException

BACKEND = Path(__file__).resolve().parents[1]
REQUIREMENT_FILES = [
    BACKEND / "requirements.txt",
    BACKEND.parent / "docker" / "sandbox-requirements.txt",
]


def test_defaults():
    s = Settings()
    assert s.IMAGE_MAX_BYTES == 10 * 1024 * 1024
    assert s.IMAGE_MAX_PER_MESSAGE == 10
    assert s.CHAT_DOCUMENT_MAX_PER_MESSAGE == 10
    assert s.CHAT_STAGE_MAX_FILES == 20
    assert s.IMAGE_MAX_PIXELS == 40_000_000
    assert s.IMAGE_MODEL_MAX_SIDE == 2000
    assert s.IMAGE_WORKER_CPU_SECONDS == 10
    assert s.IMAGE_WORKER_MEMORY_MB == 512
    assert s.IMAGE_TOKENS_ESTIMATE == 85
    assert s.IMAGE_TOKENS_ESTIMATE_BY_PROVIDER == {}
    assert s.IMAGE_WORKER_WALL_SECONDS == 20.0
    assert s.IMAGE_WORKER_MAX_OUTPUT_BYTES == 24 * 1024 * 1024
    assert s.IMAGE_WORKER_CONCURRENCY == 2


def test_pillow_is_pinned_exactly_in_both_requirement_files():
    for path in REQUIREMENT_FILES:
        lines = [
            line.strip().lower()
            for line in path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        assert "pillow==13.0.0" in lines, path
        others = [
            line for line in lines
            if re.match(r"pillow\b", line) and line != "pillow==13.0.0"
        ]
        assert others == [], path


def test_unprocessable_exception_is_422():
    exc = UnprocessableException("image_rejected")
    assert exc.status_code == 422
    assert exc.detail == "image_rejected"
