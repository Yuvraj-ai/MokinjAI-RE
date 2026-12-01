"""Per-run state shared by every file operation (standard library only)."""

from __future__ import annotations

import os

from .ledger import Entry, Ledger
from .manifest import FileInfo, take_manifest
from .paths import Resolved, VirtualRoot


class RunState:
    def __init__(
        self,
        data_dir: str,
        output_dir: str,
        work_dir: str,
        *,
        persist_output: bool = False,
        max_files: int = 50,
        max_bytes: int = 209_715_200,
        office_dir: str = "/app/office",
    ):
        self.data_dir = data_dir
        self.output_dir = output_dir
        self.work_dir = work_dir
        self.persist_output = persist_output
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.office_dir = office_dir
        self.root = VirtualRoot(output_dir, data_dir)
        self.ledger = Ledger()
        self.known: dict[str, FileInfo] = {}
        self.valid: dict[str, dict] = {}
        self.rejected_dir = os.path.join(work_dir, "rejected")

    def record_read(
        self, resolved: Resolved, *, complete: bool, line_range: tuple[int, int] | None = None
    ) -> Entry:
        return self.ledger.record_read(resolved, complete=complete, line_range=line_range)

    def delivered_list(self) -> list[dict]:
        return [self.valid[name] for name in sorted(self.valid)]

    def begin_call(self) -> dict[str, FileInfo]:
        """Snapshot /app/output before a job; the snapshot is also the hash cache."""
        self.known = take_manifest(self.output_dir, self.known)
        return dict(self.known)
