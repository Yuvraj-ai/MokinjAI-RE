"""Turn an strace log into path lists for the launcher's Landlock rules.

Build-time helper (stdlib only, never baked into the image). Usage:
    python trace_paths.py a.trace [b.trace ...]
prints the reduced read, exec and written-device lists as JSON.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field

PATH_CALLS = {"open", "openat", "openat2", "stat", "lstat", "newfstatat", "statx", "access", "faccessat", "faccessat2", "readlink", "readlinkat"}
EXEC_CALLS = {"execve", "execveat"}
# Job trees and the data/work directories are granted by the launcher itself.
IGNORED_PREFIXES = ("/app/",)
# Roots that are collapsed to a directory when a trace touches many files in one subtree.
BULK_ROOTS = ("/usr", "/lib", "/lib64", "/opt")
BULK_THRESHOLD = 5

_LINE = re.compile(r"^(?:\[pid\s+\d+\]\s*|\d+\s+)?(?P<call>[a-z0-9_]+)\((?P<args>.*)\)\s+=\s+(?P<ret>-?\d+|\?)(?:\s|$)")
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')


@dataclass
class TraceResult:
    opened: set[str] = field(default_factory=set)
    executed: set[str] = field(default_factory=set)
    written_devices: set[str] = field(default_factory=set)


def _ignored(path: str) -> bool:
    return not path.startswith("/") or path.startswith(IGNORED_PREFIXES)


def parse_trace(text: str) -> TraceResult:
    result = TraceResult()
    for line in text.splitlines():
        match = _LINE.match(line.strip())
        if not match or match["ret"] in ("-1", "?"):
            continue
        call, args = match["call"], match["args"]
        if call not in PATH_CALLS and call not in EXEC_CALLS:
            continue
        quoted = _QUOTED.search(args)
        if not quoted:
            continue
        path = quoted.group(1)
        if _ignored(path):
            continue
        if call in EXEC_CALLS:
            result.executed.add(path)
            continue
        result.opened.add(path)
        if call.startswith("open") and path.startswith("/dev/") and ("O_WRONLY" in args or "O_RDWR" in args):
            result.written_devices.add(path)
    return result


def reduce_paths(paths: set[str]) -> list[str]:
    """Collapse bulk subtrees to directories; keep every other entry (all of /etc) exact."""
    unique = set(paths)
    groups: dict[str, set[str]] = {}
    for path in unique:
        parts = path.split("/")  # ['', 'usr', 'lib', 'libreoffice', ...]
        if len(parts) > 4 and "/" + parts[1] in BULK_ROOTS:
            groups.setdefault("/".join(parts[:4]), set()).add(path)
    collapsed = {prefix for prefix, members in groups.items() if len(members) >= BULK_THRESHOLD}
    out = set()
    for path in unique:
        if any(path == c or path.startswith(c + "/") for c in collapsed):
            continue
        out.add(path)
    return sorted(out | collapsed)


def main(argv: list[str]) -> int:
    merged = TraceResult()
    for name in argv:
        with open(name, encoding="utf-8", errors="replace") as handle:
            part = parse_trace(handle.read())
        merged.opened |= part.opened
        merged.executed |= part.executed
        merged.written_devices |= part.written_devices
    json.dump(
        {
            "read": reduce_paths(merged.opened),
            "exec": reduce_paths(merged.executed),
            "devices": sorted(merged.written_devices),
        },
        sys.stdout,
        indent=1,
    )
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
