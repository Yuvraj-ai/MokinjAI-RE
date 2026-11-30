"""Test helper worker for test_limited_worker.py.

Run as ``python -m unit_tests.limited_worker_probe <mode> [arg]``.
"""

import json
import os
import subprocess
import sys
import time

from app.services.limited_worker import EXIT_LIMIT, worker_entry


def main(data: bytes, argv) -> bytes:
    mode = argv[0]
    if mode == "echo":
        return data
    if mode == "spin":
        while True:
            pass
    if mode == "alloc":
        return bytes(bytearray(2 * 1024**3))[:1]
    if mode == "sleep":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        with open(argv[1], "w") as fh:
            fh.write(str(child.pid))
        time.sleep(60)
        return b""
    if mode == "crash":
        os._exit(3)
    if mode == "env":
        return json.dumps(sorted(os.environ)).encode()
    if mode == "big":
        return b"x" * (10 * 1024 * 1024)
    raise SystemExit(2)


if __name__ == "__main__":
    # These modes must exit before the entry helper reads stdin.
    if sys.argv[1:2] == ["exit_early"]:
        os._exit(5)
    if sys.argv[1:2] == ["limit_early"]:
        os._exit(EXIT_LIMIT)
    worker_entry(main)
