"""Entry point for every file operation (standard library only).

An operation never raises to the kernel: any failure comes back as `ok: false`
with one plain sentence. Only an unknown op name is a programming error.
"""

from __future__ import annotations

from . import browse, office, readers, render, textedit
from .finish import finish_call

READ_OPS = frozenset({"inspect", "list", "find", "grep", "read"})
MUTATING_OPS = frozenset({"write", "edit", "office_finish"})

_HANDLERS = {
    "read": readers.read,
    "list": browse.list_files,
    "find": browse.find,
    "grep": browse.grep,
    "inspect": browse.inspect,
    "write": textedit.write,
    "edit": textedit.edit,
    "office_prepare": office.prepare,
    "office_finish": office.finish,
    "office_cleanup": office.cleanup,
}


def _failure(op: str, args: dict, exc: Exception) -> dict:
    reason = (str(exc).splitlines() or [type(exc).__name__])[0][:200] or type(exc).__name__
    return render.result(False, f"could not {op} '{args.get('path', '')}': {reason}")


def dispatch(op: str, args: dict, state) -> dict:
    handler = _HANDLERS.get(op)
    if handler is None:
        raise ValueError(f"unknown fileop {op!r}")
    mutating = op in MUTATING_OPS and state.persist_output
    try:
        before = state.begin_call() if mutating else None
        result = handler(state, args)
        own = result.pop("_own", None)
        if mutating:
            files = finish_call(state, before, own)
            result.update(files.as_dict())
            if result["ok"]:
                result["text"] = "\n".join([result["text"], *files.lines])
        return result
    except Exception as exc:  # noqa: BLE001 - R19: never a traceback
        return _failure(op, args, exc)
