"""Pure, standard-library-only file validators.

Kept free of app imports so the sandbox can copy this package beside the kernel.
"""

from __future__ import annotations

import io
import json
import mmap
import struct
import zlib
import zipfile

MAX_ZIP_ENTRIES = 10_000
MAX_ZIP_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
MAX_ZIP_RATIO = 1000

_RATIO_MIN_SIZE = 1024 * 1024
_EOCD_SIG = b"PK\x05\x06"
_EOCD_LEN = 22
_EOCD_SEARCH = 65_535 + _EOCD_LEN
_CD_SIG = b"PK\x01\x02"
_ZIP64_LOCATOR_SIG = b"PK\x06\x07"
_ZIP64_LOCATOR_LEN = 20
_CD_HEADER_LEN = 46
_CONTENT_TYPES_CAP = 1024 * 1024
_CFB_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ENCRYPTION_MARKERS = (
    "EncryptionInfo".encode("utf-16-le"),
    "EncryptedPackage".encode("utf-16-le"),
)


class FileOpsError(ValueError):
    def __init__(self, code: str, message: str | None = None):
        super().__init__(message or code)
        self.code = code


class _MappedFile(io.RawIOBase):
    """A read-only, seekable file over a memory map (mmap has no `seekable` before 3.13)."""

    def __init__(self, mapped: mmap.mmap):
        self._mapped = mapped
        self._pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._pos, io.SEEK_END: len(self._mapped)}[whence]
        self._pos = max(0, base + offset)
        return self._pos

    def readinto(self, buffer) -> int:
        chunk = self._mapped[self._pos : self._pos + len(buffer)]
        buffer[: len(chunk)] = chunk
        self._pos += len(chunk)
        return len(chunk)


def zip_file(data):
    """A file object for zip bytes. A memory map is wrapped, not copied, so the
    checks on a large archive touch only the pages they read."""
    if isinstance(data, mmap.mmap):
        return _MappedFile(data)
    return io.BytesIO(data)


def zip_entry_count(data: bytes) -> int | None:
    """Count the real central-directory records of a zip.

    Does not trust the end record's total or its central-directory offset (an
    attacker controls both). The walk starts where ``zipfile`` reads the
    directory (end record position minus ``size_cd``) and must end exactly at
    the end record. Returns a value above ``MAX_ZIP_ENTRIES`` as soon as the
    walk passes it, and ``None`` on any inconsistency. Never builds a ZipFile.
    """
    tail_start = max(0, len(data) - _EOCD_SEARCH)
    idx = data.rfind(_EOCD_SIG, tail_start)
    if idx < 0 or idx + _EOCD_LEN > len(data):
        return None
    (total,) = struct.unpack_from("<H", data, idx + 10)
    size_cd, cd_offset = struct.unpack_from("<II", data, idx + 12)
    if total == 0xFFFF or size_cd == 0xFFFFFFFF or cd_offset == 0xFFFFFFFF:
        return MAX_ZIP_ENTRIES + 1
    # zipfile prefers the Zip64 end record whenever a locator precedes the end
    # record, whatever the plain record says, so a locator means "too many".
    loc = idx - _ZIP64_LOCATOR_LEN
    if loc >= 0 and data[loc : loc + 4] == _ZIP64_LOCATOR_SIG:
        return MAX_ZIP_ENTRIES + 1
    pos = idx - size_cd
    if pos < 0:
        return None
    count = 0
    while pos < idx:
        if pos + _CD_HEADER_LEN > idx or data[pos : pos + 4] != _CD_SIG:
            return None
        name_len, extra_len, comment_len = struct.unpack_from("<HHH", data, pos + 28)
        pos += _CD_HEADER_LEN + name_len + extra_len + comment_len
        count += 1
        if count > MAX_ZIP_ENTRIES:
            return count
    if pos != idx:
        return None
    return count


def _unsafe_name(name: str) -> bool:
    normal = name.replace("\\", "/")
    if normal.startswith("/") or (len(normal) > 1 and normal[1] == ":"):
        return True
    return ".." in normal.split("/")


def zip_precheck(
    data: bytes,
    *,
    max_entries: int = MAX_ZIP_ENTRIES,
    max_uncompressed: int = MAX_ZIP_UNCOMPRESSED_BYTES,
    max_ratio: int = MAX_ZIP_RATIO,
) -> None:
    count = zip_entry_count(data)
    if count is None:
        raise FileOpsError("zip_invalid", "not a valid zip archive")
    if count > max_entries:
        raise FileOpsError("zip_too_many_entries", "archive has too many entries")
    try:
        zf = zipfile.ZipFile(zip_file(data))
    except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError) as exc:
        raise FileOpsError("zip_invalid", "not a valid zip archive") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise FileOpsError("zip_too_many_entries", "archive has too many entries")
        total = 0
        for info in infos:
            if _unsafe_name(info.filename):
                raise FileOpsError("zip_unsafe_name", "archive entry has an unsafe name")
            total += info.file_size
            if info.file_size > _RATIO_MIN_SIZE and info.file_size / max(info.compress_size, 1) > max_ratio:
                raise FileOpsError("zip_ratio", "archive entry compresses implausibly well")
        if total > max_uncompressed:
            raise FileOpsError("zip_too_large", "archive declares too much uncompressed data")


def is_encrypted(data: bytes) -> bool:
    """OLE/CFB container holding an encryption stream (password-protected Office file)."""
    if not data.startswith(_CFB_SIGNATURE):
        return False
    return any(marker in data for marker in _ENCRYPTION_MARKERS)


def is_macro_enabled(data: bytes) -> bool:
    """A zip with a VBA project part or a macro-enabled content type, by content.

    Returns False for non-zip data, and for a zip whose directory is unreadable
    or over the entry limit (``zip_precheck`` refuses those). A zip whose
    ``[Content_Types].xml`` cannot be read (corrupt, truncated or encrypted
    entry) raises ``FileOpsError("zip_invalid")``: it is never treated as
    "no macros".
    """
    count = zip_entry_count(data)
    if count is None or count > MAX_ZIP_ENTRIES:
        return False
    try:
        with zipfile.ZipFile(zip_file(data)) as zf:
            names = zf.namelist()
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                return True
            if "[Content_Types].xml" in names:
                try:
                    with zf.open("[Content_Types].xml") as fh:
                        return b"macroEnabled" in fh.read(_CONTENT_TYPES_CAP)
                except (zlib.error, EOFError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError) as exc:
                    raise FileOpsError("zip_invalid", "[Content_Types].xml is unreadable") from exc
    except FileOpsError:
        raise
    except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError):
        return False
    return False


def strict_utf8(data: bytes) -> str:
    if b"\x00" in data:
        raise FileOpsError("nul_byte", "file contains a NUL byte")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FileOpsError("not_utf8", "file is not valid UTF-8") from exc


def strict_json(data: bytes) -> object:
    text = strict_utf8(data)
    try:
        return json.loads(text.lstrip("\ufeff"))
    except ValueError as exc:
        raise FileOpsError("not_json", "file is not valid JSON") from exc
