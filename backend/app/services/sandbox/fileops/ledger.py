"""Run ledger: what the model has read, so edits and overwrites are guarded.

Standard library only; relative imports only. It guards honest mistakes, not
hostile code: the security boundary is the container and the host checks.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Literal

from .limits import LEDGER_HASH_MAX_BYTES
from .manifest import Delta
from .paths import Resolved
from .validators import FileOpsError

_CHANGED = "file changed since read; read it again with read_file, then retry"


@dataclass
class Entry:
    source: Literal["output", "input"]
    sha256: str | None
    size: int
    mtime_ns: int
    read_complete: bool = False
    ranges: list[list[int]] = field(default_factory=list)
    stale: bool = False


def _sha256(path: str) -> str | None:
    """Hash the whole file, or None when it is over the cap or unreadable."""
    try:
        if os.path.getsize(path) > LEDGER_HASH_MAX_BYTES:
            return None
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _line_count(path: str) -> int | None:
    """Number of lines (a last line without a newline counts), None above the cap."""
    try:
        if os.path.getsize(path) > LEDGER_HASH_MAX_BYTES:
            return None
        count = 0
        last = b"\n"
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                count += chunk.count(b"\n")
                last = chunk[-1:]
        return count if last == b"\n" else count + 1
    except OSError:
        return None


def _merge(ranges: list[list[int]]) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _stat(path: str) -> tuple[int, int]:
    try:
        info = os.stat(path)
        return info.st_size, info.st_mtime_ns
    except OSError:
        return 0, 0


class Ledger:
    def __init__(self) -> None:
        self._entries: dict[str, Entry] = {}

    def get(self, virtual: str) -> Entry | None:
        return self._entries.get(virtual)

    # -- recording ---------------------------------------------------------- #

    def record_read(self, resolved: Resolved, *, complete: bool, line_range: tuple[int, int] | None = None) -> Entry:
        sha = _sha256(resolved.real)
        size, mtime = _stat(resolved.real)
        previous = self._entries.get(resolved.virtual)
        same = previous is not None and not previous.stale and sha is not None and previous.sha256 == sha
        ranges = [list(r) for r in previous.ranges] if same else []
        is_complete = bool(complete or (same and previous.read_complete))
        if line_range is not None:
            ranges = _merge(ranges + [[line_range[0], line_range[1]]])
        if not is_complete and len(ranges) == 1 and ranges[0][0] == 1:
            total = _line_count(resolved.real)
            if total is not None and ranges[0][1] >= total:
                is_complete = True
        entry = Entry(resolved.source, sha, size, mtime, is_complete, ranges, False)
        self._entries[resolved.virtual] = entry
        return entry

    def record_write(self, resolved: Resolved, *, read_complete: bool, ranges: list[list[int]]) -> Entry:
        size, mtime = _stat(resolved.real)
        entry = Entry(
            resolved.source, _sha256(resolved.real), size, mtime, read_complete, _merge([list(r) for r in ranges]), False
        )
        self._entries[resolved.virtual] = entry
        return entry

    def drop(self, virtual: str) -> None:
        self._entries.pop(virtual, None)

    def apply_delta(self, delta: Delta) -> None:
        for name in delta.removed:
            self._entries.pop(name, None)
        for name in (*delta.added, *delta.changed):
            entry = self._entries.get(name)
            if entry is not None:
                entry.stale = True

    # -- guards ------------------------------------------------------------- #

    def _fresh_entry(self, resolved: Resolved, *, action: str) -> Entry:
        entry = self._entries.get(resolved.virtual)
        if entry is None:
            raise FileOpsError("not_read" if action == "edit" else "exists", self._no_entry(resolved.virtual, action))
        if entry.sha256 is None:
            raise FileOpsError("too_large", "file too large to edit with this tool; use execute_python")
        if entry.stale or _sha256(resolved.real) != entry.sha256:
            raise FileOpsError("stale", f"{_CHANGED} ('{resolved.virtual}')")
        return entry

    @staticmethod
    def _no_entry(virtual: str, action: str) -> str:
        if action == "edit":
            return f"edit_file needs a read first: call read_file on '{virtual}', then retry"
        return (
            f"'{virtual}' already exists. To replace it, read it with read_file, "
            "then call write_file with overwrite=true"
        )

    @staticmethod
    def _partial(virtual: str) -> FileOpsError:
        return FileOpsError(
            "partial_read",
            f"you have read only part of '{virtual}'; read the whole file (or the lines you change) with read_file, then retry",
        )

    def check_edit(self, resolved: Resolved, *, spans: list[tuple[int, int]], whole_file: bool = False) -> None:
        entry = self._fresh_entry(resolved, action="edit")
        if entry.read_complete:
            return
        if whole_file:
            raise self._partial(resolved.virtual)
        for start, end in spans:
            if not any(r[0] <= start and end <= r[1] for r in entry.ranges):
                raise self._partial(resolved.virtual)

    def check_overwrite(self, resolved: Resolved) -> None:
        entry = self._fresh_entry(resolved, action="overwrite")
        if not entry.read_complete:
            raise self._partial(resolved.virtual)
