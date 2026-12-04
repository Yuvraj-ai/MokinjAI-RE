"""Reasoning levels a model accepts and the API value sent for each.

Stored per model in `llm_profiles.reasoning_levels` as an ordered list of
`{"level": <name>, "api_value": <string or None>}`. None means the
model has no reasoning levels stored (hosted rows then fall back to LangChain data); an
empty list means the user turned levels off. `off` may have no API value: it then sends nothing
that turns reasoning on.
"""

from __future__ import annotations

from typing import Any

LEVELS: tuple[str, ...] = ("off", "minimal", "low", "medium", "high", "xhigh", "max")

# Levels taken from LangChain profile data. Kept to the three the UI offered before
# stored levels existed, so hosted rows behave as they did (a user may add others).
LANGCHAIN_LEVELS: tuple[str, ...] = ("low", "medium", "high")


# OpenRouter's reasoning effort values (sent as reasoning={"effort": value}); "none" turns
# reasoning off. Filled for catalogue models whose supported_parameters include reasoning.
ANYMODEL_NEMOTRON_ID = "am/nemotron-3-ultra-550b-a55b"

OPENROUTER_LEVELS: list[dict[str, str | None]] = [
    {"level": "off", "api_value": "none"},
    {"level": "minimal", "api_value": "minimal"},
    {"level": "low", "api_value": "low"},
    {"level": "medium", "api_value": "medium"},
    {"level": "high", "api_value": "high"},
    {"level": "xhigh", "api_value": "xhigh"},
]


class ReasoningLevelsError(ValueError):
    """A reasoning level list that cannot be stored; the message names the problem."""


def levels_from_langchain(profile: dict[str, Any]) -> list[dict[str, str | None]] | None:
    """A LangChain profile's effort levels as stored rows (API value = level name)."""
    raw = profile.get("reasoning_effort_levels")
    if not isinstance(raw, (list, tuple)):
        return None
    offered = {str(level).lower() for level in raw}
    rows = [{"level": level, "api_value": level} for level in LANGCHAIN_LEVELS if level in offered]
    return rows or None


def normalise_reasoning_levels(
    raw: list[dict[str, Any]] | None,
) -> list[dict[str, str | None]] | None:
    """None stays None (not set). [] stays [] (the user turned levels off)."""
    if raw is None:
        return None
    if not raw:
        return []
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
