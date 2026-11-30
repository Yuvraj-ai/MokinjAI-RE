"""Entry point for every file operation (standard library only).

An operation never raises to the kernel: any failure comes back as `ok: false`
with one plain sentence. Only an unknown op name is a programming error.
"""

from __future__ import annotations

from . import browse, readers, render, textedit

READ_OPS = frozenset({"inspect", "list", "find", "grep", "read"})
MUTATING_OPS = frozenset({"write", "edit"})

_HANDLERS = {
    "read": readers.read,
    "list": browse.list_files,
    "find": browse.find,
    "grep": browse.grep,
    "inspect": browse.inspect,
    "write": textedit.write,
    "edit": textedit.edit,
}


def dispatch(op: str, args: dict, state) -> dict:
    handler = _HANDLERS.get(op)
    if handler is None:
        raise ValueError(f"unknown fileop {op!r}")
    try:
        return handler(state, args)
    except Exception as exc:  # noqa: BLE001 - R19: never a traceback
        reason = (str(exc).splitlines() or [type(exc).__name__])[0][:200] or type(exc).__name__
        return render.result(False, f"could not {op} '{args.get('path', '')}': {reason}")
