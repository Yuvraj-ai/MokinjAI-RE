"""Result shape and footer text shared by every file operation (standard library only)."""

from __future__ import annotations

from .limits import FOOTER_PREFIX, RESULT_TEXT_MAX_CHARS


def footer(first: int, last: int, total: int, unit: str, *, next_call: str | None) -> str:
    head = f"{FOOTER_PREFIX} showing {first}-{last} of {total} {unit}."
    if next_call is None:
        return f"{head} End of file.]"
    return f"{head} Next: {next_call}]"


def clip(text: str) -> tuple[str, bool]:
    """Cut `text` to the result cap at a line boundary; the flag says it was cut."""
    if len(text) <= RESULT_TEXT_MAX_CHARS:
        return text, False
    cut = text.rfind("\n", 0, RESULT_TEXT_MAX_CHARS)
    return text[: cut if cut > 0 else RESULT_TEXT_MAX_CHARS], True


def fit(lines: list[str]) -> int:
    """How many whole leading lines fit the result cap (at least one)."""
    used = 0
    for index, line in enumerate(lines):
        used += len(line) + 1
        if used > RESULT_TEXT_MAX_CHARS:
            return max(index, 1)
    return len(lines)


def result(ok: bool, text: str, *, images: list | None = None) -> dict:
    return {
        "ok": ok,
        "text": text,
        "images": images if images is not None else [],
        "delta": {"added": [], "changed": [], "removed": []},
        "delivered": [],
        "not_delivered": [],
    }
