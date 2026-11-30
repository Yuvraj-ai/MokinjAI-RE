"""Content kinds, shared by the kernel-side file tools and `file_sniff`.

Standard library only; relative imports only.
"""

import io
import zipfile

from .validators import MAX_ZIP_ENTRIES, zip_entry_count

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

FAMILY_MIME = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "pdf": "application/pdf",
    "docx": DOCX,
    "xlsx": XLSX,
    "pptx": PPTX,
}

DELIVERABLE_FAMILIES = frozenset(
    {"png", "jpeg", "webp", "gif", "pdf", "docx", "xlsx", "pptx", "text"}
)

_OOXML_MAIN_PART = {
    "word/document.xml": "docx",
    "xl/workbook.xml": "xlsx",
    "ppt/presentation.xml": "pptx",
}

_EXTENSION_MIME = {
    ".csv": "text/csv",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".json": "application/json",
}

_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _office_family(data: bytes) -> str:
    count = zip_entry_count(data)
    if count is None or count > MAX_ZIP_ENTRIES:
        return "binary"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
    except (zipfile.BadZipFile, RuntimeError, ValueError, OSError, NotImplementedError):
        return "binary"
    if "[Content_Types].xml" not in names:
        return "binary"
    for part, family in _OOXML_MAIN_PART.items():
        if part in names:
            return family
    return "binary"


def content_family(data: bytes) -> str:
    """The family of the bytes: an image or document type, `text` or `binary`."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        return _office_family(data)
    if b"\x00" in data:
        return "binary"
    return "text"


def kind_of(data: bytes, name: str = "") -> str:
    """Like `content_family`, but `binary` is split into `zip`, `ole` and `binary`."""
    family = content_family(data)
    if family != "binary":
        return family
    if data.startswith(b"PK\x03\x04"):
        return "zip"
    if data.startswith(_OLE_SIGNATURE):
        return "ole"
    return "binary"


def mime_for(family: str, name: str) -> str:
    """The MIME type the store records for a file of this family and name."""
    if family != "text":
        return FAMILY_MIME[family]
    ext = ""
    if name and "." in name:
        ext = "." + name.rsplit(".", 1)[1].lower()
    return _EXTENSION_MIME.get(ext, "text/plain")
