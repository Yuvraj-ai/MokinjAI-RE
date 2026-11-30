"""Resource-limited worker launcher (file store spec R13)."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.services.limited_worker import WorkerFailed, WorkerLimits, run_worker

PROBE = "unit_tests.limited_worker_probe"
BACKEND_DIR = Path(__file__).resolve().parent.parent
LIMITS = WorkerLimits(
    cpu_seconds=5, memory_mb=512, wall_seconds=10, max_output_bytes=1_000_000
)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie still answers kill(0); check its state.
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return False
    return state != "Z"


async def test_a_worker_returns_its_stdout():
    out = await run_worker(PROBE, b"hello", LIMITS, ["echo"])
    assert out == b"hello"


async def test_cpu_limit_kills_a_spinning_worker_as_a_limit_failure():
    limits = WorkerLimits(
        cpu_seconds=1, memory_mb=512, wall_seconds=20, max_output_bytes=1000
    )
    started = time.monotonic()
    with pytest.raises(WorkerFailed) as exc:
        await run_worker(PROBE, b"", limits, ["spin"])
    assert exc.value.kind == "limit"
    assert time.monotonic() - started < 10


async def test_memory_limit_turns_a_big_allocation_into_a_limit_failure():
    limits = WorkerLimits(
        cpu_seconds=5, memory_mb=256, wall_seconds=10, max_output_bytes=1000
    )
    with pytest.raises(WorkerFailed) as exc:
        await run_worker(PROBE, b"", limits, ["alloc"])
    assert exc.value.kind == "limit"


async def test_wall_clock_kills_a_sleeping_worker_and_its_child_group(tmp_path):
    pid_file = tmp_path / "child.pid"
    limits = WorkerLimits(
        cpu_seconds=5, memory_mb=512, wall_seconds=1, max_output_bytes=1000
    )
    with pytest.raises(WorkerFailed) as exc:
        await run_worker(PROBE, b"", limits, ["sleep", str(pid_file)])
    assert exc.value.kind == "limit"
    child = int(pid_file.read_text())
    for _ in range(50):
        if not _alive(child):
            break
        time.sleep(0.1)
    assert not _alive(child)


async def test_output_over_the_cap_is_a_limit_failure():
    limits = WorkerLimits(
        cpu_seconds=5, memory_mb=512, wall_seconds=10, max_output_bytes=1_000_000
    )
    with pytest.raises(WorkerFailed) as exc:
        await run_worker(PROBE, b"", limits, ["big"])
    assert exc.value.kind == "limit"


async def test_a_worker_that_exits_with_an_unexpected_code_is_a_crash():
    with pytest.raises(WorkerFailed) as exc:
        await run_worker(PROBE, b"", LIMITS, ["crash"])
    assert exc.value.kind == "crash"


async def test_a_worker_that_exits_before_reading_stdin_is_classified_by_its_exit_code():
    big = b"x" * (20 * 1024 * 1024)
    with pytest.raises(WorkerFailed) as exc:
        await run_worker(PROBE, big, LIMITS, ["exit_early"])
    assert exc.value.kind == "crash"
    with pytest.raises(WorkerFailed) as exc:
        await run_worker(PROBE, big, LIMITS, ["limit_early"])
    assert exc.value.kind == "limit"


async def test_the_worker_environment_holds_no_application_secrets(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("JWT_SECRET_KEY", "secret")
    monkeypatch.setenv("LLM_ENCRYPTION_KEY", "secret")
    names = json.loads(await run_worker(PROBE, b"", LIMITS, ["env"]))
    for secret in ("DATABASE_URL", "JWT_SECRET_KEY", "LLM_ENCRYPTION_KEY"):
        assert secret not in names
    assert "MOKINJAY_WORKER_CPU_SECONDS" in names


def test_the_worker_import_chain_does_not_read_application_settings():
    code = (
        "import sys; import app.services.limited_worker; "
        "print('app.config' not in sys.modules)"
    )
    out = subprocess.run(
        [sys.executable, "-s", "-c", code],
        env={"PYTHONPATH": str(BACKEND_DIR)},
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip() == "True"
