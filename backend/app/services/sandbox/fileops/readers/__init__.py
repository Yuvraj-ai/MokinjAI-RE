"""Readers: pick by content kind and record every successful read once."""

from __future__ import annotations

import os

from .. import kinds, render
from ..validators import FileOpsError, is_encrypted, zip_precheck
from . import images, office, pdf, text

_LIBRARY_KINDS = frozenset({"docx", "xlsx", "pptx", "pdf", "png", "jpeg", "webp", "gif"})
_SNIFF_BYTES = 64 * 1024
_NEEDS_IMAGE = "this file type needs the sandbox image readers"
_OOXML = ("docx", "xlsx", "pptx")
_IMAGE_KINDS = frozenset({"png", "jpeg", "webp", "gif"})
_FORMAT = {"docx": "DOCX", "xlsx": "XLSX", "pptx": "PPTX", "pdf": "PDF", **{k: "image" for k in _IMAGE_KINDS}}
_AS_IMAGES = 'as="images" works on PDF files and images'
_OPAQUE = frozenset({"zip", "ole", "binary"})


def _library_reader(kind: str):
    """Looked up at call time so a test can replace a reader."""
    if kind in _IMAGE_KINDS:
        return images.read
    return {
        "docx": office.read_docx,
        "xlsx": office.read_xlsx,
        "pptx": office.read_pptx,
        "pdf": pdf.read,
    }.get(kind)


def _reason(exc: Exception) -> str:
    return (str(exc).splitlines() or [type(exc).__name__])[0][:200] or type(exc).__name__


def library_read(state, resolved, args: dict, kind: str) -> dict:
    """Office, PDF and image readers.

    The archive pre-check runs before any library opens an OOXML file, and any
    exception from a library becomes one sentence: a reader never raises.
    """
    path = args["path"]
    reader = _library_reader(kind)
    if reader is None:
        return render.result(False, _NEEDS_IMAGE)
    label = _FORMAT[kind]
    if kind in _OOXML:
        with open(resolved.real, "rb") as handle:
            data = handle.read()
        if is_encrypted(data):
            return render.result(
                False,
                f"could not open '{path}' as {label}: the file is encrypted (password-protected); "
                "try inspect_file or read it as text",
            )
        try:
            zip_precheck(data)
        except FileOpsError as exc:
            # A damaged archive is not a limit breach: the library names the damage below.
            if exc.code != "zip_invalid":
                return render.result(
                    False, f"'{path}' failed the archive safety check (zip_limits); it was not opened"
                )
        del data
    try:
        return reader(state, resolved, args)
    except ImportError:
        return render.result(False, _NEEDS_IMAGE)
    except Exception as exc:  # noqa: BLE001 - R19: a library failure is one sentence
        return render.result(
            False, f"could not open '{path}' as {label}: {_reason(exc)}; try inspect_file or read it as text"
        )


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
    name = os.path.basename(resolved.real)
    kind = kinds.kind_of(_sniff(resolved.real), name)
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if kind in _OPAQUE and extension in _OOXML:
        kind = extension  # a damaged or encrypted Office file is reported as one, not as a zip
    if args.get("as") == "images" and kind != "pdf" and kind not in _IMAGE_KINDS:
        return render.result(False, _AS_IMAGES)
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
