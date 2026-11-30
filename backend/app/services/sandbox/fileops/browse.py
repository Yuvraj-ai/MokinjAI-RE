"""Directory listing and name search over the virtual root (standard library only).

These operations never record a ledger entry: seeing a name is not reading a file.
"""

from __future__ import annotations

import os
import re
import stat
from datetime import datetime, timezone

from . import kinds, render
from .limits import FIND_DEFAULT_LIMIT, LIST_DEFAULT_LIMIT
from .paths import Entry

_HEAD_BYTES = 512
_EXTENSION_TYPES = {
    ".docx": kinds.DOCX,
    ".xlsx": kinds.XLSX,
    ".pptx": kinds.PPTX,
}


def glob_to_regex(pattern: str) -> re.Pattern:
    """`*` and `?` stay inside a segment, `**` crosses segments (Python 3.12 has no full_match)."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(ch))
            i += 1
    return re.compile("".join(out), re.DOTALL)


def _mtime(entry: Entry) -> str:
    moment = datetime.fromtimestamp(entry.mtime_ns / 1e9, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _type(entry: Entry) -> str:
    if entry.is_dir:
        return "directory"
    try:
        regular = stat.S_ISREG(os.lstat(entry.real).st_mode)
    except OSError:
        return "unknown"
    if not regular:
        return "special"
    ext = os.path.splitext(entry.virtual)[1].lower()
    if ext in _EXTENSION_TYPES:
        return _EXTENSION_TYPES[ext]
    try:
        with open(entry.real, "rb") as handle:
            head = handle.read(_HEAD_BYTES)
    except OSError:
        return "unknown"
    kind = kinds.kind_of(head, entry.virtual)
    if kind in kinds.FAMILY_MIME or kind == "text":
        return kinds.mime_for(kind, entry.virtual)
    return kind if kind in ("zip", "ole") else "binary"


def _int(value, default: int, minimum: int) -> int:
    try:
        return max(int(value), minimum)
    except (TypeError, ValueError):
        return default


def _directory_problem(state, path: str) -> dict | None:
    resolved = state.root.resolve(path)
    if not resolved.exists:
        return render.result(False, f"'{path}' was not found. Use list_files with path=\".\" to see the available files.")
    if not resolved.is_dir:
        return render.result(False, f"'{path}' is a file, not a directory. Use read_file to read it.")
    return None


def list_files(state, args: dict) -> dict:
    path = args.get("path") or "."
    problem = _directory_problem(state, path)
    if problem:
        return problem
    recursive = bool(args.get("recursive"))
    limit = _int(args.get("limit"), LIST_DEFAULT_LIMIT, 1)
    offset = _int(args.get("offset"), 0, 0)
    entries = state.root.entries(path, recursive=recursive)
    total = len(entries)
    rows = []
    for entry in entries[offset : offset + limit]:
        name = entry.virtual + ("/" if entry.is_dir else "")
        size = "" if entry.is_dir else str(entry.size)
        rows.append("\t".join([name, size, _type(entry), _mtime(entry), entry.source]))
    keep = render.fit(rows) if rows else 0
    last = offset + keep
    extra = ", recursive=true" if recursive else ""
    nxt = None if last >= total else f'list_files(path="{path}"{extra}, offset={last})'
    foot = render.footer(offset + 1 if keep else 0, last, total, "entries", next_call=nxt)
    header = "name\tsize\ttype\tmtime\tsource"
    return render.result(True, "\n".join([header, *rows[:keep], foot]))


def find(state, args: dict) -> dict:
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        return render.result(False, "find_files needs a glob pattern such as **/*.csv")
    path = args.get("path") or "."
    problem = _directory_problem(state, path)
    if problem:
        return problem
    limit = _int(args.get("limit"), FIND_DEFAULT_LIMIT, 1)
    regex = glob_to_regex(pattern)
    matches = [e for e in state.root.entries(path, recursive=True) if not e.is_dir and regex.fullmatch(e.virtual)]
    total = len(matches)
    if total == 0:
        return render.result(True, f"No files match '{pattern}' under '{path}'. Use list_files to see the names.")
    rows = [e.virtual for e in matches[:limit]]
    keep = render.fit(rows)
    nxt = None if keep >= total else f'find_files(pattern="{pattern}", path="{path}", limit={total})'
    foot = render.footer(1, keep, total, "matches", next_call=nxt)
    return render.result(True, "\n".join([*rows[:keep], foot]))
