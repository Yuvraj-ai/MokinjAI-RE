"""write_file and edit_file operations (standard library only).

Every guard answer is returned as normal tool text (`ok: false`), never raised.
New files are created exclusively (temp file, then `os.link`); overwrites and
edits replace atomically (`os.replace`). A library input is never changed:
writing or editing a path that exists only in /app/data produces a versioned
copy in /app/output.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import posixpath

from . import render
from .limits import FOOTER_PREFIX, NAME_MAX, WRITE_CONTENT_MAX_BYTES
from .paths import Resolved
from .readers import _sniff
from .validators import FileOpsError
from . import kinds

TEXT_WRITE_EXTENSIONS = frozenset({".txt", ".md", ".csv", ".json", ".html", ".svg", ".py"})

_REFUSED = "document output is not enabled for this run"
_BOM = b"\xef\xbb\xbf"
_DIFF_LINES = 200
_CLOSEST = 3
_LIBRARY_HINT = {
    "docx": ("DOCX", "python-docx"),
    "xlsx": ("XLSX", "openpyxl"),
    "pptx": ("PPTX", "python-pptx"),
    "pdf": ("PDF", "pypdf and reportlab"),
}
_EXTENSION_FAMILY = {".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx", ".pdf": "pdf"}


def _ext(name: str) -> str:
    return os.path.splitext(name)[1].lower()


# -- shared helpers ---------------------------------------------------------- #


def _syntax_error(name: str, text: str) -> str | None:
    """The parser's message (with the line) when a .json or .py text is invalid."""
    ext = _ext(name)
    if ext == ".json":
        try:
            json.loads(text.lstrip("\ufeff"))
        except ValueError as exc:
            line = getattr(exc, "lineno", 1)
            column = getattr(exc, "colno", 1)
            reason = getattr(exc, "msg", str(exc))
            return f"'{name}' is not valid JSON, nothing was written: line {line}, column {column}: {reason}"
    elif ext == ".py":
        try:
            ast.parse(text, filename=name)
        except SyntaxError as exc:
            return f"'{name}' is not valid Python, nothing was written: line {exc.lineno}: {exc.msg}"
        except ValueError as exc:  # e.g. null bytes
            return f"'{name}' is not valid Python, nothing was written: line 1: {exc}"
    return None


def _store(output_dir: str, name: str, data: bytes, *, exclusive: bool) -> None:
    """Write `data` to a temp file, then link (exclusive) or replace it onto `name`."""
    target = os.path.join(output_dir, name)
    temp = os.path.join(output_dir, f".{name}.{os.getpid()}.tmp")
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            view = memoryview(data)
            while len(view):
                written = os.write(fd, view)
                view = view[written:]
        finally:
            os.close(fd)
        if exclusive:
            os.link(temp, target)
        else:
            os.replace(temp, target)
    finally:
        try:
            os.unlink(temp)
        except OSError:
            pass


def _exists_text(state, name: str) -> str:
    return state.ledger._no_entry(name, "overwrite")


def _guarded(handler, op_label: str):
    def run(state, args: dict) -> dict:
        if not state.persist_output:
            return render.result(False, _REFUSED)
        name = args.get("path", "") if isinstance(args, dict) else ""
        try:
            return handler(state, args)
        except FileOpsError as exc:
            return render.result(False, str(exc))
        except FileExistsError:
            return render.result(False, _exists_text(state, str(name)))
        except OSError as exc:
            reason = exc.strerror or str(exc)
            return render.result(False, f"could not write '{name}': {reason}")

    run.__name__ = op_label
    return run


def _need_str(args: dict, key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str):
        raise FileOpsError("bad_args", f"{key} must be a string")
    return value


def _fresh_resolved(state, name: str) -> Resolved:
    return Resolved(name, os.path.join(state.output_dir, name), "output", True, False)


# -- write ------------------------------------------------------------------- #


def _write(state, args: dict) -> dict:
    path = _need_str(args, "path")
    content = _need_str(args, "content")
    overwrite = bool(args.get("overwrite", False))
    name = state.root.write_target(path)
    ext = _ext(name)
    if ext not in TEXT_WRITE_EXTENSIONS:
        allowed = ", ".join(sorted(TEXT_WRITE_EXTENSIONS))
        raise FileOpsError(
            "type", f"write_file only handles text files ({allowed}); use execute_python for {ext or 'this file type'}"
        )
    if len(name) > NAME_MAX:
        raise FileOpsError("bad_name", f"file names are limited to {NAME_MAX} characters")
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise FileOpsError("not_utf8", "content cannot be encoded as UTF-8") from exc
    if len(data) > WRITE_CONTENT_MAX_BYTES:
        raise FileOpsError("too_large", f"content is over {WRITE_CONTENT_MAX_BYTES // 2**20} MiB; use execute_python")
    last = next((line for line in reversed(content.splitlines()) if line.strip()), "")
    if last.startswith(FOOTER_PREFIX):
        raise FileOpsError("footer", "content ends with a read_file footer line; remove it and write only the file text")
    problem = _syntax_error(name, content)
    if problem:
        raise FileOpsError("syntax", problem)

    resolved = state.root.resolve(name)
    note = ""
    target = name
    exclusive = True
    if resolved.exists:
        if resolved.is_dir:
            raise FileOpsError("is_dir", f"'{name}' is a directory")
        if not overwrite:
            raise FileOpsError("exists", _exists_text(state, name))
        state.ledger.check_overwrite(resolved)
        if resolved.source == "output":
            exclusive = False
        else:
            target = state.root.free_name(name)
            note = f" '{name}' is an input file and is unchanged; use '{target}' for further edits."
    _store(state.output_dir, target, data, exclusive=exclusive)
    state.ledger.record_write(_fresh_resolved(state, target), read_complete=True, ranges=[])
    verb = "Overwrote" if not exclusive else "Wrote"
    out = render.result(True, f"{verb} '{target}' ({len(data)} bytes).{note}")
    out["_own"] = target
    return out


write = _guarded(_write, "write")


# -- edit -------------------------------------------------------------------- #


def _not_text(path: str, kind: str, ext: str) -> FileOpsError:
    family = kind if kind in _LIBRARY_HINT else _EXTENSION_FAMILY.get(ext)
    if family in _LIBRARY_HINT:
        label, library = _LIBRARY_HINT[family]
        return FileOpsError(
            "not_text",
            f"'{path}' is a {label} file. write_file and edit_file only handle text files; "
            f"use execute_python with {library} to change it.",
        )
    return FileOpsError("not_text", f"'{path}' is not a text file; edit_file only handles text files")


def _match_starts(text: str, needle: str) -> list[int]:
    found: list[int] = []
    at = text.find(needle)
    while at != -1:
        found.append(at)
        at = text.find(needle, at + len(needle))
    return found


def _line_span(text: str, start: int, needle: str) -> tuple[int, int]:
    first = text.count("\n", 0, start) + 1
    extra = needle.count("\n") - (1 if needle.endswith("\n") else 0)
    return first, first + max(extra, 0)


def _closest(path: str, lines: list[str], old: str) -> str:
    probe = old.split("\n", 1)[0]
    ranked = []
    for number, line in enumerate(lines, 1):
        ratio = difflib.SequenceMatcher(None, probe, line, autojunk=False).ratio()
        if ratio > 0:
            ranked.append((-ratio, number, line))
    ranked.sort()
    best = sorted(ranked[:_CLOSEST], key=lambda item: item[1])
    head = f"old_string was not found in '{path}'."
    if not best:
        return f"{head} No similar lines; read the file again with read_file."
    shown = "\n".join(f"{number:>6}\t{line[:200]}" for _, number, line in best)
    return f"{head} Closest lines:\n{shown}"


def _diff(before: str, after: str, name: str) -> str:
    lines = list(
        difflib.unified_diff(before.split("\n"), after.split("\n"), f"a/{name}", f"b/{name}", n=3, lineterm="")
    )
    if len(lines) > _DIFF_LINES:
        lines = [*lines[:_DIFF_LINES], "[diff cut]"]
    return "\n".join(lines)


def _new_ranges(previous, spans: list[tuple[int, int]], new_n: str) -> list[list[int]]:
    """Read ranges after an edit: the unchanged head, the edited regions, the shifted tail."""
    new_extra = max(new_n.count("\n") - (1 if new_n.endswith("\n") else 0), 0)
    first_start = spans[0][0]
    last_end = spans[-1][1]
    total_delta = sum(new_extra - (end - start) for start, end in spans)
    ranges: list[list[int]] = []
    for low, high in previous.ranges:
        if low < first_start:
            ranges.append([low, min(high, first_start - 1)])
        if low > last_end:
            ranges.append([low + total_delta, high + total_delta])
    delta = 0
    for start, end in spans:
        begin = start + delta
        ranges.append([begin, begin + new_extra])
        delta += new_extra - (end - start)
    return ranges


def _edit(state, args: dict) -> dict:
    path = _need_str(args, "path")
    old = _need_str(args, "old_string")
    new = _need_str(args, "new_string")
    replace_all = bool(args.get("replace_all", False))
    if old == new:
        raise FileOpsError("identical", "old_string and new_string are identical; nothing to change")
    if old == "":
        raise FileOpsError("empty", "old_string must not be empty")
    resolved = state.root.resolve(path)
    if not resolved.exists:
        raise FileOpsError("missing", f"'{path}' was not found. Use list_files to see the available files.")
    if resolved.is_dir:
        raise FileOpsError("is_dir", f"'{path}' is a directory. Use list_files to see what it holds.")
    kind = kinds.kind_of(_sniff(resolved.real), os.path.basename(resolved.real))
    ext = _ext(resolved.virtual)
    if kind != "text" or ext in _EXTENSION_FAMILY:
        raise _not_text(path, kind, ext)
    state.ledger.check_edit(resolved, spans=[])  # not read, stale, too large

    with open(resolved.real, "rb") as handle:
        raw = handle.read()
    bom = raw.startswith(_BOM)
    try:
        text = (raw[len(_BOM) :] if bom else raw).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FileOpsError("not_utf8", f"'{path}' is not valid UTF-8; use execute_python") from exc
    crlf = text.count("\r\n")
    if crlf and text.count("\n") > crlf:
        raise FileOpsError("mixed_eol", f"'{path}' has mixed line endings; use execute_python")
    body = text.replace("\r\n", "\n") if crlf else text
    old_n = old.replace("\r\n", "\n")
    new_n = new.replace("\r\n", "\n")

    starts = _match_starts(body, old_n)
    if not starts:
        raise FileOpsError("no_match", _closest(path, body.split("\n"), old_n))
    spans = [_line_span(body, at, old_n) for at in starts]
    if len(starts) > 1 and not replace_all:
        lines = ", ".join(str(first) for first, _ in spans)
        raise FileOpsError(
            "ambiguous",
            f"old_string matches {len(starts)} places (lines {lines}); add more context or set replace_all=true",
        )
    state.ledger.check_edit(resolved, spans=spans)

    updated = body.replace(old_n, new_n) if replace_all else body.replace(old_n, new_n, 1)
    problem = _syntax_error(resolved.virtual, updated)
    if problem:
        raise FileOpsError("syntax", problem)
    payload = updated.replace("\n", "\r\n") if crlf else updated
    data = (_BOM if bom else b"") + payload.encode("utf-8")

    previous = state.ledger.get(resolved.virtual)
    if resolved.source == "output":
        target = resolved.virtual
        _store(state.output_dir, target, data, exclusive=False)
        lead = f"Edited '{target}'."
    else:
        target = state.root.free_name(posixpath.basename(resolved.virtual))
        _store(state.output_dir, target, data, exclusive=True)
        lead = (
            f"edited a copy: wrote '{target}'; '{resolved.virtual}' is unchanged. "
            f"Use '{target}' for further edits."
        )
    complete = bool(previous and previous.read_complete)
    ranges = [] if complete else _new_ranges(previous, spans, new_n)
    state.ledger.record_write(_fresh_resolved(state, target), read_complete=complete, ranges=ranges)
    changes = len(starts) if replace_all else 1
    out = render.result(True, f"{lead} {changes} replacement(s).\n{_diff(body, updated, resolved.virtual)}")
    out["_own"] = target
    return out


edit = _guarded(_edit, "edit")
