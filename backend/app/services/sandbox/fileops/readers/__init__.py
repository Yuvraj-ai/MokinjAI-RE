"""Readers: pick by content kind and record every successful read once."""

from __future__ import annotations

import os

from .. import kinds, render
from . import text

_LIBRARY_KINDS = frozenset({"docx", "xlsx", "pptx", "pdf", "png", "jpeg", "webp", "gif"})
_SNIFF_BYTES = 64 * 1024
_NEEDS_IMAGE = "this file type needs the sandbox image readers"


def library_read(state, resolved, args: dict, kind: str) -> dict:
    """Office, PDF and image readers; the library-backed ones arrive with the image tasks."""
    return render.result(False, _NEEDS_IMAGE)


def _sniff(path: str) -> bytes:
    with open(path, "rb") as handle:
        head = handle.read(_SNIFF_BYTES)
        if head.startswith(b"PK\x03\x04"):
            head += handle.read()
    return head


def read(state, args: dict) -> dict:
    path = args["path"]
    resolved = state.root.resolve(path)
    if not resolved.exists:
        return render.result(False, f"'{path}' was not found. Use list_files to see the available files.")
    if resolved.is_dir:
        return render.result(False, f"'{path}' is a directory. Use list_files to see what it holds.")
    kind = kinds.kind_of(_sniff(resolved.real), os.path.basename(resolved.real))
    if kind == "text":
        result = text.read(state, resolved, args)
    elif kind == "zip":
        result = text.read_zip(resolved, args)
    elif kind in _LIBRARY_KINDS:
        result = library_read(state, resolved, args, kind)
    else:
        result = render.result(
            False, f"'{path}' is a binary file that cannot be read as text. Use inspect_file for its details."
        )
    record = result.pop("_record", None)
    if record is not None:
        complete, line_range = record
        state.record_read(resolved, complete=complete, line_range=line_range)
    return result
