"""Manifest value types for /app/output.

Standard library only; relative imports only. The diff itself lands with the
manifest task; the ledger needs only these two shapes.
"""

from __future__ import annotations

from dataclasses import dataclass, field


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
