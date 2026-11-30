"""Validate one file in /app/output by its name and sniffed content (standard library only).

`validate_output` returns a reason from the closed kernel set, or None when the
file can be delivered. It never raises. Checks that need a format library
(OOXML reopen, images, PDF) are separate functions; a missing library fails
closed with `invalid_format`.
"""

from __future__ import annotations

import codecs
import mmap
import os
import stat

from . import kinds
from .limits import NAME_MAX, PIXEL_CAP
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
    """Reopen an OOXML file with its format library; any failure is `invalid_format`."""
    module = __import__(_OOXML_MODULE[family])  # ImportError fails closed in the caller
    try:
        if family == "docx":
            module.Document(real_path)
        elif family == "pptx":
            module.Presentation(real_path)
        else:
            workbook = module.load_workbook(real_path, read_only=True)
            workbook.close()
    except Exception:  # noqa: BLE001 - the library's own errors vary widely
        return "invalid_format"
    return None


_IMAGE_FORMATS = ["PNG", "JPEG", "WEBP", "GIF"]


def _check_image(real_path: str) -> str | None:
    import warnings

    from PIL import Image

    previous = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = PIXEL_CAP
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(real_path, formats=_IMAGE_FORMATS) as image:
                    width, height = image.size
                    if width * height > PIXEL_CAP:
                        return "pixel_cap"
                    image.verify()
                with Image.open(real_path, formats=_IMAGE_FORMATS) as image:
                    image.load()
            except (Image.DecompressionBombError, Image.DecompressionBombWarning):
                return "pixel_cap"
            except Exception:  # noqa: BLE001
                return "invalid_format"
    finally:
        Image.MAX_IMAGE_PIXELS = previous
    return None


def _check_pdf(real_path: str) -> str | None:
    from pypdf import PdfReader

    try:
        reader = PdfReader(real_path)
        if reader.is_encrypted:
            return "invalid_format"
        if len(reader.pages) < 1:
            return "invalid_format"
    except ImportError:
        raise
    except Exception:  # noqa: BLE001
        return "invalid_format"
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
        if not head.startswith(b"PK\x03\x04"):
            return _check_content(real_path, name, head, head)
        # A zip is mapped, not read: a ~90 MiB archive must not be copied into memory.
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            return _check_content(real_path, name, head, mapped)


def _check_content(real_path: str, name: str, head: bytes, data) -> str | None:
    global last_note
    if is_encrypted(head):
        return "encrypted"
    if data is head:
        kind = kinds.kind_of(data, name)
    else:
        family = kinds._office_family(data)
        kind = "zip" if family == "binary" else family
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
