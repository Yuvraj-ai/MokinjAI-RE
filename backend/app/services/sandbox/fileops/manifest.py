"""Manifest of /app/output and the before/after diff.

Standard library only; relative imports only. A manifest maps each file under
/app/output (relative posix path) to its size, mtime and cached hash, so a
before/after diff shows what a call added, changed or removed.
"""

from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass, field

from .limits import LEDGER_HASH_MAX_BYTES


@dataclass(frozen=True)
class FileInfo:
    size: int
    mtime_ns: int
    sha256: str | None
    special: bool = False


@dataclass
class Delta:
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, list[str]]:
        return {"added": list(self.added), "changed": list(self.changed), "removed": list(self.removed)}


def _sha256(path: str, cap: int) -> str | None:
    """Hash the file, or None when it is over `cap` bytes or unreadable."""
    try:
        if os.path.getsize(path) > cap:
            return None
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def take_manifest(
    output_dir: str, known: dict[str, FileInfo], hash_cap: int = LEDGER_HASH_MAX_BYTES
) -> dict[str, FileInfo]:
    """List every file under `output_dir` without following links.

    Symlinks, FIFOs and devices are `special`. A hash in `known` is reused when
    the size and mtime still match, so unchanged files are never rehashed.
    """
    found: dict[str, FileInfo] = {}
    for dirpath, dirnames, filenames in os.walk(output_dir):
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            try:
                info = os.lstat(full)
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode):
                continue
            key = os.path.relpath(full, output_dir).replace(os.sep, "/")
            if not stat.S_ISREG(info.st_mode):
                found[key] = FileInfo(info.st_size, info.st_mtime_ns, None, True)
                continue
            cached = known.get(key)
            same = (
                cached is not None
                and not cached.special
                and cached.size == info.st_size
                and cached.mtime_ns == info.st_mtime_ns
            )
            sha = cached.sha256 if same else _sha256(full, hash_cap)
            found[key] = FileInfo(info.st_size, info.st_mtime_ns, sha)
    return found


def _changed(old: FileInfo, new: FileInfo) -> bool:
    if old.special != new.special or old.size != new.size:
        return True
    if old.sha256 is not None and new.sha256 is not None:
        return old.sha256 != new.sha256
    return old.mtime_ns != new.mtime_ns


def diff(before: dict[str, FileInfo], after: dict[str, FileInfo]) -> Delta:
    return Delta(
        added=sorted(name for name in after if name not in before),
        changed=sorted(name for name in after if name in before and _changed(before[name], after[name])),
        removed=sorted(name for name in before if name not in after),
    )
