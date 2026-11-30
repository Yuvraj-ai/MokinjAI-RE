"""Validate one file in /app/output by its name and sniffed content (standard library only).

`validate_output` returns a reason from the closed kernel set, or None when the
file can be delivered. It never raises. Checks that need a format library
(OOXML reopen, images, PDF) are separate functions; a missing library fails
closed with `invalid_format`.
"""

from __future__ import annotations

import codecs
import os
import stat

from . import kinds
from .limits import NAME_MAX
from .reasons import KERNEL_REASONS
from .validators import (
    FileOpsError,
    is_encrypted,
    is_macro_enabled,
    strict_json,
    strict_utf8,
    zip_precheck,
)

UNDELIVERABLE_NOTE = (
    "this file type cannot be delivered; deliverables are DOCX, XLSX, PPTX, PDF, "
    "CSV, TXT, MD, JSON, HTML, SVG, PNG, JPEG, WebP, GIF"
)
NOTE_BACKEND = "cannot be checked on this sandbox backend"

# Why the last call said no, for the status text. The kernel is single-threaded.
last_note: str | None = None

_HEADER_BYTES = 8 * 1024
_CHUNK = 1 << 20
_ZIP_KINDS = frozenset({"docx", "xlsx", "pptx", "zip"})
_EXTENSION_FAMILY = {
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".pptx": "pptx",
    ".pdf": "pdf",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".gif": "gif",
}
_OOXML_MODULE = {"docx": "docx", "xlsx": "openpyxl", "pptx": "pptx"}


def _bad_name(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return (
        "/" in name
        or "\\" in name
        or name.startswith(".")
        or len(name) > NAME_MAX
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    )


# -- library-backed checks (filled in with the image tasks) ------------------ #


def _reopen_ooxml(real_path: str, family: str) -> str | None:
    """Reopen an OOXML file with its format library; the reopen itself comes with the image task."""
    __import__(_OOXML_MODULE[family])  # ImportError fails closed in the caller
    return None


def _check_image(real_path: str) -> str | None:
    return None


def _check_pdf(real_path: str) -> str | None:
    return None


# -- stdlib checks ------------------------------------------------------------ #


def _check_text(real_path: str, name: str) -> str | None:
    decoder = codecs.getincrementaldecoder("utf-8")()
    with open(real_path, "rb") as handle:
        while True:
            chunk = handle.read(_CHUNK)
            if not chunk:
                break
            if b"\x00" in chunk:
                return "invalid_format"
            try:
                decoder.decode(chunk)
            except UnicodeDecodeError:
                return "not_utf8"
        try:
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            return "not_utf8"
    if name.lower().endswith(".json"):
        with open(real_path, "rb") as handle:
            strict_json(handle.read())
    return None


def _check(real_path: str, name: str) -> str | None:
    global last_note
    if _bad_name(name):
        return "bad_name"
    info = os.lstat(real_path)
    if not stat.S_ISREG(info.st_mode):
        return "invalid_format"
    with open(real_path, "rb") as handle:
        head = handle.read(_HEADER_BYTES)
        data = head + handle.read() if head.startswith(b"PK\x03\x04") else head
    if is_encrypted(head):
        return "encrypted"
    kind = kinds.kind_of(data, name)
    if kind in _ZIP_KINDS:
        try:
            zip_precheck(data)
            if is_macro_enabled(data):
                return "macro_file"
        except FileOpsError:
            return "zip_limits"
    expected = _EXTENSION_FAMILY.get(os.path.splitext(name)[1].lower())
    if expected is not None and kind != expected:
        return "invalid_format"
    if kind in _OOXML_MODULE:
        try:
            return _reopen_ooxml(real_path, kind)
        except ImportError:
            last_note = NOTE_BACKEND
            return "invalid_format"
    if kind in ("png", "jpeg", "webp", "gif"):
        return _check_image(real_path)
    if kind == "pdf":
        return _check_pdf(real_path)
    if kind == "text":
        return _check_text(real_path, name)
    last_note = UNDELIVERABLE_NOTE
    return "invalid_format"


def validate_output(real_path: str, name: str) -> str | None:
    global last_note
    last_note = None
    try:
        return _check(real_path, name)
    except FileOpsError as exc:
        return exc.code if exc.code in KERNEL_REASONS else "invalid_format"
    except ImportError:
        last_note = NOTE_BACKEND
        return "invalid_format"
    except Exception:  # noqa: BLE001 - R19: one bad file never aborts the others
        return "invalid_format"
