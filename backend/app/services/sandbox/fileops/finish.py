"""After every job that can write files: validate, cap, quarantine, report.

Standard library only; relative imports only. `finish_call` compares the
/app/output manifest before and after a call, validates each added or changed
file, applies the file-count and byte caps (newest files of this call first),
moves rejected files to /app/work/rejected, and keeps the ledger and the
delivered list in step. One bad file never aborts the others.
"""

from __future__ import annotations

import os
import shutil
import signal
import threading
import time
from dataclasses import dataclass

from . import kinds, validate
from .limits import VALIDATION_BUDGET_S
from .manifest import Delta, FileInfo, diff, take_manifest
from .readers import _sniff
from .reasons import render_status

_SLOW = "validation took too long"


@dataclass
class CallFiles:
    delta: Delta
    delivered: list[dict]
    not_delivered: list[dict]
    lines: list[str]

    def as_dict(self) -> dict:
        return {
            "delta": self.delta.as_dict(),
            "delivered": [dict(item) for item in self.delivered],
            "not_delivered": [dict(item) for item in self.not_delivered],
        }


class _BudgetExceeded(BaseException):
    """Raised by the alarm; a BaseException so validators cannot swallow it."""


def _on_alarm(signum, frame):  # noqa: ARG001
    raise _BudgetExceeded


def _arm(seconds: float):
    if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "setitimer"):
        return None
    previous = signal.signal(signal.SIGALRM, _on_alarm)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    return previous


def _disarm(previous) -> None:
    if previous is None:
        return
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, previous)


def _validate(real: str, name: str, deadline: float) -> tuple[str | None, str | None]:
    """The reason (or None) and an explanatory note, within the call's budget."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return "invalid_format", _SLOW
    previous = _arm(remaining)
    try:
        validate.last_note = None
        return validate.validate_output(real, name), validate.last_note
    except _BudgetExceeded:
        return "invalid_format", _SLOW
    except Exception:  # noqa: BLE001 - one bad file never aborts the others
        return "invalid_format", None
    finally:
        _disarm(previous)


def _mime(real: str, name: str) -> str:
    try:
        return kinds.mime_for(kinds.content_family(_sniff(real)), name)
    except Exception:  # noqa: BLE001
        return "application/octet-stream"


def _free_rejected(folder: str, flat: str) -> str:
    stem, ext = os.path.splitext(flat)
    candidate = flat
    number = 2
    while os.path.lexists(os.path.join(folder, candidate)):
        candidate = f"{stem} ({number}){ext}"
        number += 1
    return os.path.join(folder, candidate)


def _quarantine(state, name: str, info: FileInfo, notes: list[str]) -> None:
    real = os.path.join(state.output_dir, name)
    if not info.special:
        try:
            os.makedirs(state.rejected_dir, exist_ok=True)
            destination = _free_rejected(state.rejected_dir, name.replace("/", "__"))
            shutil.copy2(real, destination)
        except OSError:
            notes.append(f"'{name}': no copy was kept (the work area is out of space).")
    try:
        os.unlink(real)
    except OSError:
        pass


def _remove_empty_directories(output_dir: str) -> None:
    for dirpath, _dirnames, _filenames in os.walk(output_dir, topdown=False):
        if dirpath == output_dir or os.path.islink(dirpath):
            continue
        try:
            os.rmdir(dirpath)
        except OSError:
            pass


def _apply_caps(state, after: dict[str, FileInfo], good: list[str], quarantined: dict[str, str]) -> None:
    """Quarantine this call's newest valid files while the output is over a cap."""
    newest = sorted(good, key=lambda name: (-after[name].mtime_ns, name))
    kept = {name for name in after if name not in quarantined}
    for name in list(newest):
        if len(kept) <= state.max_files:
            break
        quarantined[name] = "output_cap_files"
        kept.discard(name)
        newest.remove(name)
    total = sum(after[name].size for name in kept)
    for name in list(newest):
        if total <= state.max_bytes:
            break
        quarantined[name] = "output_cap_bytes"
        total -= after[name].size
        newest.remove(name)


def finish_call(
    state, before: dict[str, FileInfo], own: str | None = None, *, budget_s: float = VALIDATION_BUDGET_S
) -> CallFiles:
    after = take_manifest(state.output_dir, state.known)
    delta = diff(before, after)
    deadline = time.monotonic() + budget_s
    notes: list[str] = []
    quarantined: dict[str, str] = {}
    good: list[str] = []
    for name in [*delta.added, *delta.changed]:
        reason, note = _validate(os.path.join(state.output_dir, name), name, deadline)
        if reason is None:
            good.append(name)
            continue
        quarantined[name] = reason
        if note:
            notes.append(f"Note for '{name}': {note}")
    _apply_caps(state, after, good, quarantined)

    for name in sorted(quarantined):
        _quarantine(state, name, after[name], notes)
    _remove_empty_directories(state.output_dir)

    for name in delta.removed:
        state.valid.pop(name, None)
    for name in quarantined:
        state.valid.pop(name, None)
    for name in good:
        if name in quarantined:
            continue
        real = os.path.join(state.output_dir, name)
        state.valid[name] = {
            "name": name,
            "size": after[name].size,
            "sha256": after[name].sha256,
            "mime_type": _mime(real, name),
        }

    ledger_delta = Delta(
        added=[name for name in delta.added if name != own],
        changed=[name for name in delta.changed if name != own],
        removed=list(delta.removed),
    )
    state.ledger.apply_delta(ledger_delta)
    for name in quarantined:
        state.ledger.drop(name)
    state.known = take_manifest(state.output_dir, state.known)

    delivered = state.delivered_list()
    not_delivered = [{"name": name, "reason": quarantined[name]} for name in sorted(quarantined)]
    lines = render_status(
        delivered, not_delivered, max_files=state.max_files, max_bytes=state.max_bytes
    ).splitlines()
    return CallFiles(delta, delivered, not_delivered, [*lines, *notes])
