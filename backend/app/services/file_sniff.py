"""Content sniffing for uploads (file store spec R6).

`sniff_family` decides what a file really is from its bytes and returns the
allow-listed MIME type, or raises a 400 with a stable code. The library path
uses it as a type check only; chat uploads and generated files add
`strict_validate` on top.
"""

from app.services.sandbox.fileops import (
    FileOpsError,
    is_encrypted,
    strict_json,
    strict_utf8,
    zip_precheck,
)

# `content_family` and `_office_family` live in fileops.kinds; the names stay exported here.
from app.services.sandbox.fileops.kinds import _office_family, content_family  # noqa: F401
from app.utils.errors import BadRequestException

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

CHAT_UPLOAD_MIME_TYPES = frozenset(
    {
        DOCX,
        XLSX,
        PPTX,
        "application/pdf",
        "text/csv",
        "text/plain",
        "text/markdown",
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
    }
)

_FAMILY_MIME = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "pdf": "application/pdf",
    "docx": DOCX,
    "xlsx": XLSX,
    "pptx": PPTX,
}

_TEXT_TYPES = frozenset({"text/plain", "text/markdown", "text/csv", "application/json"})

_EXTENSION_MIME = {
    ".csv": "text/csv",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".json": "application/json",
}


_UNSUPPORTED_BRANDS = frozenset(
    {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif"}
)
_BMP_DIB_SIZES = frozenset({12, 40, 52, 56, 108, 124})


class FileTypeError(BadRequestException):
    """The content is not the declared type, or the type is not allowed."""


class FileInvalidError(BadRequestException):
    """The content fails a strict rule (`invalid_file: <code>`)."""


def _text_mime(allow_list: frozenset[str], declared: str | None, filename: str | None) -> str:
    if declared in _TEXT_TYPES and declared in allow_list:
        return declared
    if declared in allow_list:
        # An allow-listed non-text type declared for text content.
        raise FileTypeError("type_mismatch")
    ext = ""
    if filename and "." in filename:
        ext = "." + filename.rsplit(".", 1)[1].lower()
    mapped = _EXTENSION_MIME.get(ext)
    if mapped is not None:
        if mapped not in allow_list:
            raise FileTypeError("type_not_allowed")
        return mapped
    return "text/plain"


def sniff_family(
    data: bytes,
    allow_list: frozenset[str],
    *,
    declared: str | None = None,
    filename: str | None = None,
) -> str:
    """Return the allow-listed MIME type matching the content, or raise `FileTypeError`."""
    if is_encrypted(data):
        raise FileTypeError("encrypted_file")
    family = content_family(data)
    if family == "binary":
        raise FileTypeError("type_mismatch")
    if family == "text":
        return _text_mime(allow_list, declared, filename)
    mime = _FAMILY_MIME[family]
    if declared is not None and declared != mime:
        raise FileTypeError("type_mismatch")
    if mime not in allow_list:
        raise FileTypeError("type_not_allowed")
    return mime


def is_unsupported_image(data: bytes) -> bool:
    """True for HEIC/HEIF/AVIF, BMP or TIFF content (images the allow-list refuses).

    Looked at only after `sniff_family` rejected the bytes, so the route can answer
    `image_type_not_supported` for them and keep `type_mismatch` for other content.
    """
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in _UNSUPPORTED_BRANDS:
        return True
    if len(data) >= 18 and data[:2] == b"BM":
        if int.from_bytes(data[14:18], "little") in _BMP_DIB_SIZES:
            return True
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return True
    return False


def strict_validate(data: bytes, mime_type: str) -> None:
    """Strict rules for chat uploads and generated files; raises `FileInvalidError`."""
    try:
        if mime_type in {"text/plain", "text/markdown", "text/csv"}:
            strict_utf8(data)
        elif mime_type == "application/json":
            strict_json(data)
        elif mime_type in {DOCX, XLSX, PPTX}:
            zip_precheck(data)
    except FileOpsError as exc:
        raise FileInvalidError(f"invalid_file: {exc.code}") from exc
