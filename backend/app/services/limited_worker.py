"""Resource-limited worker subprocess launcher (file store spec R13).

Runs untrusted-input parsing in a child process with CPU, memory, wall-clock and
output limits. Imports only the standard library, so a worker started with
``-m`` never loads application settings or secrets.
"""

import asyncio
import os
import signal
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

EXIT_LIMIT = 87
_CPU_ENV = "MOKINJAY_WORKER_CPU_SECONDS"
_MEM_ENV = "MOKINJAY_WORKER_MEMORY_MB"
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
_CHUNK = 64 * 1024


@dataclass(frozen=True)
class WorkerLimits:
    cpu_seconds: int
    memory_mb: int
    wall_seconds: float
    max_output_bytes: int


class WorkerFailed(Exception):
    def __init__(self, kind: Literal["limit", "crash"], detail: str):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail


def _minimal_env(limits: WorkerLimits) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONPATH": str(BACKEND_DIR),
        "PYTHONDONTWRITEBYTECODE": "1",
        _CPU_ENV: str(limits.cpu_seconds),
        _MEM_ENV: str(limits.memory_mb),
    }


def _kill_group(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


async def _feed(proc: asyncio.subprocess.Process, payload: bytes) -> None:
    """Write the payload; a worker that already exited is classified later."""
    stdin = proc.stdin
    if stdin is None:
        return
    try:
        stdin.write(payload)
        await stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        try:
            stdin.close()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


async def _drain_stdout(proc: asyncio.subprocess.Process, cap: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    assert proc.stdout is not None
    while True:
        chunk = await proc.stdout.read(_CHUNK)
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > cap:
            raise WorkerFailed("limit", "output over the cap")
        chunks.append(chunk)


async def run_worker(
    module: str,
    payload: bytes,
    limits: WorkerLimits,
    args: Sequence[str] = (),
) -> bytes:
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-s",
            "-m",
            module,
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=_minimal_env(limits),
            cwd=BACKEND_DIR,
            start_new_session=True,
        )
    except OSError as exc:
        raise WorkerFailed("crash", f"spawn failed: {exc}") from exc

    async def _run() -> bytes:
        feed = asyncio.ensure_future(_feed(proc, payload))
        try:
            out = await _drain_stdout(proc, limits.max_output_bytes)
            await feed
            await proc.wait()
            return out
        finally:
            if not feed.done():
                feed.cancel()

    try:
        out = await asyncio.wait_for(_run(), timeout=limits.wall_seconds)
    except asyncio.TimeoutError as exc:
        _kill_group(proc)
        await proc.wait()
        raise WorkerFailed("limit", "wall-clock limit") from exc
    except BaseException:  # includes the output-cap WorkerFailed and cancellation
        _kill_group(proc)
        await proc.wait()
        raise
    # Reap anything the worker left in its group.
    _kill_group(proc)

    code = proc.returncode
    if code == 0:
        return out
    if code == EXIT_LIMIT or (code is not None and code < 0):
        raise WorkerFailed("limit", f"exit code {code}")
    raise WorkerFailed("crash", f"exit code {code}")


def worker_entry(main: Callable[[bytes, Sequence[str]], bytes]) -> None:
    """Apply limits, read stdin, run ``main`` and write its bytes to stdout."""
    import resource

    cpu = int(os.environ.get(_CPU_ENV, "0"))
    mem_mb = int(os.environ.get(_MEM_ENV, "0"))
    if cpu > 0:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    if mem_mb > 0:
        limit = mem_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        data = sys.stdin.buffer.read()
        result = main(data, sys.argv[1:])
        sys.stdout.buffer.write(result)
        sys.stdout.buffer.flush()
    except MemoryError:
        os._exit(EXIT_LIMIT)
