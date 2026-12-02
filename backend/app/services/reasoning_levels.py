"""Reasoning levels a model accepts and the API value sent for each.

Stored per model in `llm_profiles.reasoning_levels` as an ordered list of
`{"level": <name>, "api_value": <string or None>}`. None (or an empty list) means the
model has no reasoning control. `off` may have no API value: it then sends nothing
that turns reasoning on.
"""

from __future__ import annotations

from typing import Any

LEVELS: tuple[str, ...] = ("off", "minimal", "low", "medium", "high", "xhigh", "max")


class ReasoningLevelsError(ValueError):
    """A reasoning level list that cannot be stored; the message names the problem."""


def normalise_reasoning_levels(
    raw: list[dict[str, Any]] | None,
) -> list[dict[str, str | None]] | None:
    if not raw:
        return None
    rows: dict[str, str | None] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ReasoningLevelsError("Each reasoning level needs a level and an API value")
        level = str(item.get("level") or "").strip().lower()
        if level not in LEVELS:
            raise ReasoningLevelsError(
                f"Unknown reasoning level {level or '(empty)'}; use one of {', '.join(LEVELS)}"
            )
        if level in rows:
            raise ReasoningLevelsError(f"Reasoning level {level} is listed twice")
        value = str(item.get("api_value") or "").strip() or None
        if value is None and level != "off":
            raise ReasoningLevelsError(f"Reasoning level {level} needs an API value")
        rows[level] = value
    return [{"level": level, "api_value": rows[level]} for level in LEVELS if level in rows]
