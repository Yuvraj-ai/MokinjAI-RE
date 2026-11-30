"""Directory listing and name search over the virtual root (standard library only).

These operations never record a ledger entry: seeing a name is not reading a file.
"""

from __future__ import annotations

import codecs
import io
import os
import re
import stat
import zipfile
from datetime import datetime, timezone

from . import kinds, render
from .limits import FIND_DEFAULT_LIMIT, GREP_DEFAULT_LIMIT, LEDGER_HASH_MAX_BYTES, LIST_DEFAULT_LIMIT
from .paths import Entry
from .validators import MAX_ZIP_ENTRIES, FileOpsError, is_encrypted, is_macro_enabled, zip_entry_count, zip_precheck

_HEAD_BYTES = 512
_SNIFF_BYTES = 64 * 1024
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


# -- grep ------------------------------------------------------------------ #

_GREP_FILE_MAX_BYTES = 32 * 1024 * 1024
_GREP_MODES = ("files", "content", "count")


def _grep_targets(state, path: str, glob: str | None) -> list[Entry]:
    resolved = state.root.resolve(path)
    if resolved.is_dir:
        entries = [e for e in state.root.entries(path, recursive=True) if not e.is_dir]
    else:
        try:
            stat_result = os.stat(resolved.real)
        except OSError:
            return []
        entries = [Entry(resolved.virtual, resolved.real, resolved.source, False, stat_result.st_size, stat_result.st_mtime_ns)]
    if glob:
        regex = glob_to_regex(glob)
        entries = [
            e for e in entries if regex.fullmatch(e.virtual) or ("/" not in glob and regex.fullmatch(os.path.basename(e.virtual)))
        ]
    return entries


def _grep_lines(entry: Entry) -> list[str] | None:
    """The decoded lines of a text file, or None when it is binary, not UTF-8 or too large."""
    if entry.size > _GREP_FILE_MAX_BYTES:
        return None
    try:
        if not stat.S_ISREG(os.lstat(entry.real).st_mode):
            return None
        with open(entry.real, "rb") as handle:
            data = handle.read()
        if b"\x00" in data:
            return None
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return text.splitlines()


def _content_rows(entry: Entry, lines: list[str], hits: list[int], context: int) -> list[tuple[str, bool]]:
    """Rows as (text, is_hit); context rows and group separators are not hits."""
    shown: set[int] = set()
    for index in hits:
        shown.update(range(max(index - context, 0), min(index + context, len(lines) - 1) + 1))
    hit_set = set(hits)
    rows: list[tuple[str, bool]] = []
    previous = -2
    for index in sorted(shown):
        if context and previous >= 0 and index != previous + 1:
            rows.append(("--", False))
        sep = ":" if index in hit_set else "-"
        rows.append((f"{entry.virtual}{sep}{index + 1}{sep}{lines[index]}", index in hit_set))
        previous = index
    return rows


def grep(state, args: dict) -> dict:
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        return render.result(False, "grep_files needs a pattern")
    path = args.get("path") or "."
    resolved = state.root.resolve(path)
    if not resolved.exists:
        return render.result(False, f"'{path}' was not found. Use list_files with path=\".\" to see the available files.")
    mode = args.get("output") or "files"
    if mode not in _GREP_MODES:
        return render.result(False, "output must be one of: files, content, count")
    try:
        regex = re.compile(re.escape(pattern) if args.get("literal") else pattern)
    except re.error as exc:
        return render.result(False, f"invalid regular expression: {exc}")
    context = _int(args.get("context"), 0, 0)
    limit = _int(args.get("limit"), GREP_DEFAULT_LIMIT, 1)
    skipped = 0
    rows: list[str] = []
    hit_flags: list[bool] = []
    taken_hits = 0
    total = 0
    for entry in _grep_targets(state, path, args.get("glob")):
        lines = _grep_lines(entry)
        if lines is None:
            skipped += 1
            continue
        hits = [i for i, line in enumerate(lines) if regex.search(line)]
        if not hits:
            continue
        if mode == "content":
            total += len(hits)
            room = limit - taken_hits
            if room > 0:
                for text, is_hit in _content_rows(entry, lines, hits[:room], context):
                    rows.append(text)
                    hit_flags.append(is_hit)
                taken_hits += min(room, len(hits))
        else:
            total += 1
            if len(rows) < limit:
                rows.append(entry.virtual if mode == "files" else f"{entry.virtual}:{len(hits)}")
    unit = "matches" if mode == "content" else "files"
    suffix = f" {skipped} binary or non-UTF-8 files skipped." if skipped else ""
    if total == 0:
        return render.result(True, f"No matches for '{pattern}' under '{path}'.{suffix}")
    keep = render.fit(rows)
    shown = sum(hit_flags[:keep]) if mode == "content" else keep
    nxt = None if shown >= total else f'grep_files(pattern="{pattern}", path="{path}", output="{mode}", limit={total})'
    foot = render.footer(1, shown, total, unit, next_call=nxt)
    if suffix:
        foot = foot[:-1] + suffix + "]"
    return render.result(True, "\n".join([*rows[:keep], foot]))


# -- inspect --------------------------------------------------------------- #

_ZIP_KINDS = frozenset({"zip", kinds.DOCX, kinds.XLSX, kinds.PPTX})
_BOM = b"\xef\xbb\xbf"


def _library_details(kind: str, real: str) -> list[str]:
    """Sheets, pages and dimensions; each part imports its library lazily."""
    if kind == "xlsx":
        from .readers import office

        return [f"sheets: {', '.join(office.sheet_summaries(real))}"]
    if kind == "pdf":
        from .readers import pdf

        return [f"pages: {pdf.page_count(real)}"]
    if kind in ("png", "jpeg", "webp", "gif"):
        from .readers import images

        width, height, mode = images.dimensions(real)
        return [f"dimensions: {width}x{height}", f"mode: {mode}"]
    return []


def _text_facts(real: str) -> list[str]:
    decoder = codecs.getincrementaldecoder("utf-8")()
    newlines = 0
    last = b""
    size = 0
    with open(real, "rb") as handle:
        first = handle.read(len(_BOM))
        bom = first == _BOM
        chunk = b"" if bom else first
        while True:
            try:
                decoder.decode(chunk)
            except UnicodeDecodeError:
                return ["encoding: not utf-8"]
            newlines += chunk.count(b"\n")
            size += len(chunk)
            if chunk:
                last = chunk[-1:]
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
    try:
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return ["encoding: not utf-8"]
    lines = newlines + (1 if size and last != b"\n" else 0)
    return [f"encoding: {'utf-8 with BOM' if bom else 'utf-8'}", f"lines: {lines}"]


def _zip_ratio(data: bytes) -> str | None:
    count = zip_entry_count(data)
    if count is None or count > MAX_ZIP_ENTRIES:
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError):
        return None
    packed = sum(i.compress_size for i in infos)
    unpacked = sum(i.file_size for i in infos)
    return f"{unpacked / max(packed, 1):.1f}"


def inspect(state, args: dict) -> dict:
    path = args.get("path")
    if not isinstance(path, str) or not path:
        return render.result(False, "inspect_file needs a path")
    resolved = state.root.resolve(path)
    if not resolved.exists:
        return render.result(False, f"'{path}' was not found. Use list_files to see the available files.")
    if resolved.is_dir:
        return render.result(False, f"'{path}' is a directory. Use list_files to see what it holds.")
    stat_result = os.lstat(resolved.real)
    entry = Entry(resolved.virtual, resolved.real, resolved.source, False, stat_result.st_size, stat_result.st_mtime_ns)
    type_name = _type(entry)
    lines = [f"path: {resolved.virtual}", f"source: {resolved.source}", f"size: {stat_result.st_size}", f"type: {type_name}"]
    if type_name == "special":
        return render.result(True, "\n".join(lines))
    with open(resolved.real, "rb") as handle:
        head = handle.read(_SNIFF_BYTES)
        if head.startswith(b"PK\x03\x04") and stat_result.st_size <= LEDGER_HASH_MAX_BYTES:
            head += handle.read()
    kind = kinds.kind_of(head, os.path.basename(resolved.real))
    if kind == "text":
        lines.extend(_text_facts(resolved.real))
        lines.extend(["macros: no", "encrypted: no"])
        return render.result(True, "\n".join(lines))
    data = head
    if len(head) < stat_result.st_size and stat_result.st_size <= LEDGER_HASH_MAX_BYTES:
        with open(resolved.real, "rb") as handle:
            data = handle.read()
    readable = len(data) == stat_result.st_size
    try:
        macros = ("yes" if is_macro_enabled(data) else "no") if readable else "unknown"
        encrypted = ("yes" if is_encrypted(data) else "no") if readable else "unknown"
    except FileOpsError:
        macros = encrypted = "unknown"
    lines.extend(["encoding: binary", f"macros: {macros}", f"encrypted: {encrypted}"])
    if kind in _ZIP_KINDS and readable:
        ratio = _zip_ratio(data)
        if ratio is not None:
            lines.append(f"zip_ratio: {ratio}")
    try:
        if data.startswith(b"PK\x03\x04"):
            # R6: the archive pre-check runs before any library opens an OOXML file.
            if not readable:
                raise FileOpsError("zip_limits", "archive too large to check")
            zip_precheck(data)
        lines.extend(_library_details(kind, resolved.real))
    except Exception:  # noqa: BLE001 - missing libraries or an unreadable file omit the field
        pass
    return render.result(True, "\n".join(lines))
