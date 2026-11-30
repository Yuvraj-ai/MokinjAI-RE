"""Host-side caps on what a run may hand back (layer 2; silent, ADR-010).

One implementation shared by every collection path (Docker, subprocess, Instabox client,
daemon). Only regular files are admitted. A file is admitted when it fits the file count
and the byte total, judged from the header or lstat size before any content is read; a
file that does not fit is skipped and the walk goes on, so a later smaller file may still
fit. Drops are logged once per collection and never announced to the model.
"""

import posixpath
import tarfile
from dataclasses import dataclass
from typing import Iterable

from app.logging import logger


@dataclass(frozen=True)
class OutputCaps:
    max_files: int = 50
    max_total_bytes: int = 200 * 2**20


class UnsafeOutputPath(ValueError):
    """An archive member whose name is absolute or climbs out with `..`."""


def check_member_name(name: str) -> None:
    if name.startswith("/") or ".." in posixpath.normpath(name).split("/"):
        raise UnsafeOutputPath(name)


class OutputCapper:
    """Counts admitted files and bytes; `admit` is True only for a file that fits."""

    def __init__(self, caps: OutputCaps, *, source: str) -> None:
        self._caps = caps
        self._source = source
        self.files = 0
        self.total = 0
        self.over_file_cap = 0
        self.over_byte_cap = 0

    def admit(self, name: str, size: int) -> bool:
        if self.files + 1 > self._caps.max_files:
            self.over_file_cap += 1
            return False
        if self.total + size > self._caps.max_total_bytes:
            self.over_byte_cap += 1
            return False
        self.files += 1
        self.total += size
        return True

    def log_summary(self) -> None:
        dropped = self.over_file_cap + self.over_byte_cap
        if not dropped:
            return
        logger.warning(
            f"Sandbox output ({self._source}): dropped {dropped} file(s), "
            f"{self.over_file_cap} over the {self._caps.max_files} file cap and "
            f"{self.over_byte_cap} over the {self._caps.max_total_bytes} byte cap; "
            f"kept {self.files} file(s), {self.total} bytes"
        )


def read_tar_capped(
    archive: tarfile.TarFile, caps: OutputCaps, *, source: str
) -> list[tuple[str, bytes]]:
    """Regular files of `archive` within `caps`, in archive order, `./` stripped.

    Works on a stream (`r|*`): a member that is not admitted is never read. Links,
    devices, FIFOs and directories are skipped. Raises `UnsafeOutputPath` for any member
    with an absolute or `..` name.
    """
    capper = OutputCapper(caps, source=source)
    entries: list[tuple[str, bytes]] = []
    for member in archive:
        check_member_name(member.name)
        if not member.isreg():
            continue
        name = posixpath.normpath(member.name)
        if not capper.admit(name, member.size):
            continue
        handle = archive.extractfile(member)
        if handle is None:
            continue
        entries.append((name, handle.read()))
    capper.log_summary()
    return entries


def cap_entries(
    entries: Iterable[tuple[str, bytes]], caps: OutputCaps, *, source: str
) -> list[tuple[str, bytes]]:
    """The same admission for `(name, bytes)` pairs already in memory, in the given order."""
    capper = OutputCapper(caps, source=source)
    kept = [(name, data) for name, data in entries if capper.admit(name, len(data))]
    capper.log_summary()
    return kept
