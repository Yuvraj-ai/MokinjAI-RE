"""Byte-level sample builders for file validation tests.

The image and PDF samples carry a valid signature plus padding; they are not
decodable files. Nothing here needs a third-party package.
"""

from __future__ import annotations

import io
import struct
import zipfile

_EOCD_SIG = b"PK\x05\x06"


def zip_bytes(names: dict[str, bytes], *, comment: bytes = b"", deflate: bool = False) -> bytes:
    buf = io.BytesIO()
    compression = zipfile.ZIP_DEFLATED if deflate else zipfile.ZIP_STORED
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, content in names.items():
            zf.writestr(name, content)
        zf.comment = comment
    return buf.getvalue()


def zip_with_lying_count(n_entries: int, claimed: int = 1) -> bytes:
    """A zip of `n_entries` empty entries whose end record total is patched to `claimed`.

    The central-directory size and offset are left true, so zipfile still walks
    every record.
    """
    data = bytearray(zip_bytes({f"e{i}": b"" for i in range(n_entries)}))
    pos = bytes(data).rfind(_EOCD_SIG)
    struct.pack_into("<HH", data, pos + 8, claimed, claimed)
    return bytes(data)


def minimal_docx() -> bytes:
    return zip_bytes(
        {
            "[Content_Types].xml": b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
            "word/document.xml": b"<w:document/>",
        }
    )


def minimal_xlsx_stub() -> bytes:
    return zip_bytes(
        {
            "[Content_Types].xml": b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
            "xl/workbook.xml": b"<workbook/>",
        }
    )


def minimal_pptx() -> bytes:
    return zip_bytes(
        {
            "[Content_Types].xml": b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
            "ppt/presentation.xml": b"<p:presentation/>",
        }
    )


def pdf_bytes() -> bytes:
    return b"%PDF-1.4\n%%EOF"


def png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def jpeg_bytes() -> bytes:
    return b"\xff\xd8\xff\xe0" + b"\x00" * 32


def webp_bytes() -> bytes:
    return b"RIFF" + struct.pack("<I", 36) + b"WEBP" + b"\x00" * 32


def gif_bytes() -> bytes:
    return b"GIF89a" + b"\x00" * 32


def cfb_encrypted() -> bytes:
    return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64 + "EncryptionInfo".encode("utf-16-le") + b"\x00" * 32


def exe_bytes() -> bytes:
    return b"MZ" + b"\x00" * 64
