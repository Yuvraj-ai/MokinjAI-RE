"""Per-format instruction packs for model-written Python (xlsx, docx, pptx, pdf).

The packs are Markdown files next to this module. `file_format_guide` returns one pack plus
the common rules. A pack may hold conditional sections, each marker alone on its line:

    {{office}} ... {{/office}}    kept only when the office image is in use
    {{^office}} ... {{/office}}   kept only on the base image

Sections do not nest. Files are read on every call; nothing is cached.
"""

from __future__ import annotations

from pathlib import Path

FORMATS: tuple[str, ...] = ("xlsx", "docx", "pptx", "pdf")
PACKS_DIR: Path = Path(__file__).parent

_OPEN_OFFICE = "{{office}}"
_OPEN_BASE = "{{^office}}"
_CLOSE = "{{/office}}"
_MARKERS = (_OPEN_OFFICE, _OPEN_BASE, _CLOSE)
_ECHO_LIMIT = 40


def render_sections(text: str, *, office: bool) -> str:
    """Resolve the conditional sections; raise ValueError for a malformed template."""
    out: list[str] = []
    keep = True
    in_section = False
    for number, line in enumerate(text.splitlines(keepends=True), start=1):
        bare = line.rstrip("\r\n").strip()
        if bare in _MARKERS:
            if bare == _CLOSE:
                if not in_section:
                    raise ValueError(f"line {number}: {_CLOSE} without an opener")
                in_section = False
                keep = True
            else:
                if in_section:
                    raise ValueError(f"line {number}: sections do not nest")
                in_section = True
                keep = office if bare == _OPEN_OFFICE else not office
            continue
        if any(marker in line for marker in _MARKERS):
            raise ValueError(f"line {number}: a section marker must be alone on its line")
        if keep:
            out.append(line)
    if in_section:
        raise ValueError("a section is never closed")
    return "".join(out)


def normalise_format(value: str) -> str | None:
    """Return the format name for a tool argument, or None when it is not one."""
    name = value.strip().lower()
    if name.startswith("."):
        name = name[1:]
    return name if name in FORMATS else None


def unknown_format_text(value: str) -> str:
    return f"Unknown format {value[:_ECHO_LIMIT]!r}. Valid formats: {', '.join(FORMATS)}."


def get_guide(value: str, *, office: bool = False) -> str:
    """The pack for a format followed by the common rules, or the unknown-format text."""
    name = normalise_format(value)
    if name is None:
        return unknown_format_text(value)
    pack = render_sections((PACKS_DIR / f"{name}.md").read_text(encoding="utf-8"), office=office)
    common = render_sections((PACKS_DIR / "common.md").read_text(encoding="utf-8"), office=office)
    return pack.rstrip() + "\n\n" + common.rstrip() + "\n"
