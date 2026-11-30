"""Readers for text, CSV, notebook and zip listings (standard library only)."""

from __future__ import annotations

import csv
import json
import re
import zipfile

from .. import render
from ..limits import LINE_CHAR_CAP, READ_DEFAULT_LIMIT, READ_DEFAULT_OFFSET
from ..paths import Resolved

_CUT_NOTE = f" [line cut at {LINE_CHAR_CAP} characters]"
_REPLACED_NOTE = "[note: invalid UTF-8 bytes were shown as U+FFFD]"
_INT = re.compile(r"^[+-]?\d+$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DTYPE_ROWS = 1000


def window(args: dict) -> tuple[int, int]:
    offset = max(int(args.get("offset") or READ_DEFAULT_OFFSET), 1)
    limit = max(int(args.get("limit") or READ_DEFAULT_LIMIT), 1)
    return offset, limit


def _next_call(virtual: str, offset: int) -> str:
    return f'read_file(path="{virtual}", offset={offset})'


def _cap_line(text: str) -> tuple[str, bool]:
    if len(text) > LINE_CHAR_CAP:
        return text[:LINE_CHAR_CAP] + _CUT_NOTE, True
    return text, False


def _empty(unit: str) -> dict:
    out = render.result(True, render.footer(0, 0, 0, unit, next_call=None))
    out["_record"] = (True, None)
    return out


def read_text(resolved: Resolved, args: dict) -> dict:
    offset, limit = window(args)
    wanted: list[tuple[str, bool]] = []
    replaced = False
    total = 0
    with open(resolved.real, "rb") as handle:
        for raw in handle:
            total += 1
            if offset <= total < offset + limit:
                raw = raw.rstrip(b"\n")
                raw = raw[:-1] if raw.endswith(b"\r") else raw
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    text = raw.decode("utf-8", errors="replace")
                    replaced = True
                wanted.append(_cap_line(text))
    if total == 0:
        return _empty("lines")
    if offset > total:
        out = render.result(True, f"offset {offset} is past the end of the file ({total} lines)")
        out["_record"] = (False, None)
        return out
    numbered = [f"{offset + i:>6}\t{text}" for i, (text, _) in enumerate(wanted)]
    keep = render.fit(numbered)
    last = offset + keep - 1
    nxt = None if last >= total else _next_call(resolved.virtual, last + 1)
    extra = [_REPLACED_NOTE] if replaced else []
    foot = render.footer(offset, last, total, "lines", next_call=nxt)
    out = render.result(True, "\n".join([*numbered[:keep], *extra, foot]))
    cut_at = next((i for i, (_, cut) in enumerate(wanted[:keep]) if cut), None)
    good = keep if cut_at is None else cut_at
    line_range = (offset, offset + good - 1) if good > 0 else None
    out["_record"] = (offset == 1 and last == total and cut_at is None, line_range)
    return out


def _is_float(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


def _dtype(values: list[str]) -> str:
    present = [v.strip() for v in values if v.strip() != ""]
    if not present:
        return "text"
    if all(v.lower() in ("true", "false") for v in present):
        return "bool"
    if all(_INT.match(v) for v in present):
        return "int"
    if all(_is_float(v) for v in present):
        return "float"
    if all(_DATE.match(v) for v in present):
        return "date"
    return "text"


def read_csv(resolved: Resolved, args: dict) -> dict:
    offset, limit = window(args)
    sample: list[list[str]] = []
    wanted: list[tuple[str, bool]] = []
    header: list[str] = []
    total = 0
    with open(resolved.real, encoding="utf-8-sig", errors="replace", newline="") as handle:
        for index, row in enumerate(csv.reader(handle)):
            if index == 0:
                header = row
                continue
            total += 1
            if total <= _DTYPE_ROWS:
                sample.append(row)
            if offset <= total < offset + limit:
                wanted.append(_cap_line(",".join(row)))
    if not header:
        return _empty("rows")
    dtypes = ", ".join(f"{name} ({_dtype([r[i] for r in sample if i < len(r)])})" for i, name in enumerate(header))
    rows = [text for text, _ in wanted]
    keep = render.fit(rows) if rows else 0
    cut = any(c for _, c in wanted[:keep])
    last = offset + keep - 1
    nxt = None if last >= total else _next_call(resolved.virtual, last + 1)
    foot = render.footer(offset if keep else 0, max(last, 0), total, "rows", next_call=nxt)
    head = [f"header: {','.join(header)}", f"columns: {dtypes}", f"{total} rows"]
    out = render.result(True, "\n".join([*head, *rows[:keep], foot]))
    out["_record"] = (offset == 1 and last >= total and not cut, None)
    return out


def _listing(resolved: Resolved, args: dict, items: list[str], unit: str) -> dict:
    offset, limit = window(args)
    total = len(items)
    shown = items[offset - 1 : offset - 1 + limit]
    keep = render.fit(shown) if shown else 0
    last = offset + keep - 1
    nxt = None if last >= total else _next_call(resolved.virtual, last + 1)
    foot = render.footer(offset if keep else 0, max(last, 0), total, unit, next_call=nxt)
    out = render.result(True, "\n".join([*shown[:keep], foot]))
    out["_record"] = (False, None)
    return out


def read_ipynb(resolved: Resolved, args: dict) -> dict:
    with open(resolved.real, encoding="utf-8") as handle:
        notebook = json.load(handle)
    items = []
    for index, cell in enumerate(notebook.get("cells", []), start=1):
        source = cell.get("source", "")
        source = "".join(source) if isinstance(source, list) else str(source)
        first = source.splitlines()[0] if source.strip() else ""
        items.append(f"[cell {index}] ({cell.get('cell_type', 'unknown')}) {_cap_line(first)[0]}")
    return _listing(resolved, args, items, "cells")


def read_zip(resolved: Resolved, args: dict) -> dict:
    with zipfile.ZipFile(resolved.real) as archive:
        items = [f"{info.file_size:>10}\t{info.filename}" for info in archive.infolist()]
    return _listing(resolved, args, items, "entries")


def read(state, resolved: Resolved, args: dict) -> dict:
    name = resolved.virtual.lower()
    if name.endswith(".ipynb"):
        return read_ipynb(resolved, args)
    if name.endswith(".csv"):
        return read_csv(resolved, args)
    return read_text(resolved, args)
