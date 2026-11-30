"""Virtual root for the file tools: `/app/output` first, then `/app/data`.

Standard library only; relative imports only. A path is a relative posix path.
Everything that could leave a root, or pass through a symlink, is refused.
"""

from __future__ import annotations

import os
import posixpath
from dataclasses import dataclass
from typing import Literal

from .validators import FileOpsError

_ESCAPE_MESSAGE = "path must be inside the sandbox"


@dataclass(frozen=True)
class Resolved:
    virtual: str
    real: str
    source: Literal["output", "input"]
    exists: bool
    is_dir: bool


@dataclass(frozen=True)
class Entry:
    virtual: str
    real: str
    source: Literal["output", "input"]
    is_dir: bool
    size: int
    mtime_ns: int


def _escape() -> FileOpsError:
    return FileOpsError("path_escape", _ESCAPE_MESSAGE)


def _normalise(path: str, *, allow_root: bool) -> str:
    """Return the cleaned virtual path ('' is the root), or raise path_escape."""
    if not isinstance(path, str) or "\0" in path or path.startswith("/"):
        raise _escape()
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise _escape()
    if not parts:
        if allow_root and path in ("", "."):
            return ""
        raise _escape()
    return posixpath.join(*parts)


class VirtualRoot:
    def __init__(self, output_dir: str, data_dir: str):
        self.output_dir = output_dir
        self.data_dir = data_dir
        self._roots = (("output", os.path.realpath(output_dir)), ("input", os.path.realpath(data_dir)))

    # -- resolution --------------------------------------------------------- #

    def _candidate(self, root: str, virtual: str) -> str:
        joined = os.path.join(root, virtual) if virtual else root
        if os.path.realpath(joined) != os.path.normpath(joined):
            raise _escape()
        return joined

    def _resolve_clean(self, virtual: str) -> Resolved:
        candidates = [(source, self._candidate(root, virtual)) for source, root in self._roots]
        for source, real in candidates:
            if os.path.lexists(real):
                return Resolved(virtual or ".", real, source, True, os.path.isdir(real))
        source, real = candidates[0]
        return Resolved(virtual or ".", real, source, False, False)

    def resolve(self, path: str) -> Resolved:
        if path == ".":
            return self._resolve_clean("")
        return self._resolve_clean(_normalise(path, allow_root=False))

    # -- listing ------------------------------------------------------------ #

    def entries(self, path: str = ".", recursive: bool = False) -> list[Entry]:
        virtual = _normalise(path, allow_root=True)
        found: dict[str, Entry] = {}
        for source, root in self._roots:
            base = self._candidate(root, virtual)
            if not os.path.isdir(base):
                continue
            walk_deep = recursive and source == "input"
            self._collect(found, source, root, base, walk_deep)
        return sorted(found.values(), key=lambda e: (e.virtual.casefold(), e.virtual))

    def _collect(self, found: dict[str, Entry], source: str, root: str, base: str, deep: bool) -> None:
        for dirpath, dirnames, filenames in os.walk(base):
            for name in dirnames + filenames:
                full = os.path.join(dirpath, name)
                if os.path.islink(full):
                    continue
                virtual = os.path.relpath(full, root).replace(os.sep, "/")
                if virtual in found:
                    continue
                try:
                    stat = os.stat(full)
                except OSError:
                    continue
                found[virtual] = Entry(
                    virtual, full, source, os.path.isdir(full), 0 if os.path.isdir(full) else stat.st_size, stat.st_mtime_ns
                )
            if not deep:
                break

    # -- writing ------------------------------------------------------------ #

    def write_target(self, path: str) -> str:
        virtual = _normalise(path, allow_root=False)
        if "/" in virtual:
            raise FileOpsError("not_flat", "deliverables go directly in /app/output; use a plain file name")
        return virtual

    def free_name(self, name: str) -> str:
        def taken(candidate: str) -> bool:
            return any(os.path.lexists(os.path.join(root, candidate)) for _, root in self._roots)

        if not taken(name):
            return name
        stem, ext = os.path.splitext(name)
        number = 2
        while taken(f"{stem} ({number}){ext}"):
            number += 1
        return f"{stem} ({number}){ext}"
