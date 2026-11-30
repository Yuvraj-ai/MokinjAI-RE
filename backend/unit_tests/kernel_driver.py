"""Launch the real sandbox kernel as a process and drive it over its socket.

Shared by the kernel tests that need flags (`--persist-output` and the output caps).
No Docker: the kernel is a plain script, run with the venv's interpreter, exactly as
the subprocess backend runs it.
"""

import os
import socket
import struct
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from app.services.sandbox.protocol import read_message, send_request

KERNEL_PATH = Path(__file__).resolve().parents[1] / "app" / "services" / "sandbox" / "kernel.py"


class Driver:
    def __init__(self, socket_path: str, root: Path):
        self.socket_path = socket_path
        self.root = root

    def job(self, **request):
        request.setdefault("kind", "python")
        request.setdefault("timeout", 10.0)
        return send_request(self.socket_path, request, timeout=float(request["timeout"]) + 10)

    def python(self, code, **kw):
        return self.job(kind="python", code=code, **kw)

    def fileop(self, op, timeout=10.0, **args):
        return self.job(kind="fileop", tool_name=op, tool_args=args, timeout=timeout)

    def send_raw(self, body: bytes):
        """Send one frame with an arbitrary body and return the decoded reply."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(15)
            sock.connect(self.socket_path)
            sock.sendall(struct.pack("!I", len(body)) + body)
            return read_message(sock)

    def outputs(self) -> dict[str, bytes]:
        directory = self.root / "output"
        found = {}
        for dirpath, _dirs, names in os.walk(directory):
            for name in names:
                full = Path(dirpath) / name
                found[full.relative_to(directory).as_posix()] = full.read_bytes()
        return found


@contextmanager
def running_kernel(tmp_path, *, persist=False, max_files=None, max_bytes=None):
    for name in ("data", "work", "output"):
        (tmp_path / name).mkdir(exist_ok=True)
    socket_path = str(tmp_path / "kernel.sock")
    command = [
        sys.executable, str(KERNEL_PATH),
        "--socket", socket_path,
        "--data-dir", str(tmp_path / "data"),
        "--work-dir", str(tmp_path / "work"),
        "--output-dir", str(tmp_path / "output"),
    ]
    if persist:
        command.append("--persist-output")
    if max_files is not None:
        command += ["--max-output-files", str(max_files)]
    if max_bytes is not None:
        command += ["--max-output-bytes", str(max_bytes)]
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(300):
            if os.path.exists(socket_path):
                break
            time.sleep(0.01)
        else:
            process.kill()
            raise AssertionError(f"the kernel never created its socket: {process.stderr.read()!r}")
        yield Driver(socket_path, tmp_path)
    finally:
        process.terminate()
        process.wait(timeout=5)
