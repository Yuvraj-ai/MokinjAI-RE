"""PDF reader: text (pypdf), tables (pdfplumber) and page images (pypdfium2)."""

from __future__ import annotations

import os
import re

from .. import render
from ..limits import PAGE_IMAGE_MAX_DPI, PAGE_IMAGE_MAX_SIDE, PAGE_IMAGES_MAX_PER_CALL
from ..paths import Resolved
from . import images as image_reader
from . import text as text_reader

DEFAULT_PAGES = 5
_RANGE = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+))?\s*$")


def _pages(args: dict, total: int) -> tuple[int, int] | None:
    """(first, last), 1-based and clipped to the document; None when the argument is malformed."""
    requested = args.get("pages")
    if not requested:
        return 1, min(DEFAULT_PAGES, total)
    match = _RANGE.match(str(requested))
    if not match:
        return None
    first = int(match.group(1))
    last = int(match.group(2) or first)
    if first < 1 or last < first:
        return None
    return first, min(last, total)


def page_count(real: str) -> int:
    import pypdf

    return len(pypdf.PdfReader(real).pages)


def _tables(real: str, first: int, last: int) -> dict[int, list[str]]:
    found: dict[int, list[str]] = {}
    try:
        import pdfplumber

        with pdfplumber.open(real) as document:
            for number in range(first, last + 1):
                rows: list[str] = []
                for table in document.pages[number - 1].extract_tables():
                    for row in table:
                        rows.append(" | ".join("" if cell is None else str(cell).replace("\n", " ") for cell in row))
                if rows:
                    found[number] = rows
    except Exception:  # noqa: BLE001 - tables are a bonus; the text stands without them
        return found
    return found


def _read_text(resolved: Resolved, total: int, window: tuple[int, int]) -> dict:
    import pypdf

    first, last = window
    reader = pypdf.PdfReader(resolved.real)
    tables = _tables(resolved.real, first, last)
    blocks: list[str] = []
    cut_any = False
    for number in range(first, last + 1):
        body = (reader.pages[number - 1].extract_text() or "").strip()
        lines = [f"[page {number}]"]
        lines.extend(body.splitlines() if body else ["no text layer on this page"])
        if number in tables:
            lines.append("[tables]")
            lines.extend(tables[number])
        capped = []
        for line in lines:
            line, cut = text_reader._cap_line(line)
            cut_any = cut_any or cut
            capped.append(line)
        blocks.append("\n".join(capped))
    keep = render.fit(blocks) if blocks else 0
    shown_last = first + keep - 1 if keep else 0
    nxt = None
    if shown_last < total:
        nxt = f'read_file(path="{resolved.virtual}", pages="{shown_last + 1}-{shown_last + DEFAULT_PAGES}")'
    foot = render.footer(first if keep else 0, shown_last, total, "pages", next_call=nxt)
    out = render.result(True, "\n".join([*blocks[:keep], foot]))
    out["_record"] = (first == 1 and shown_last >= total and not cut_any and keep == len(blocks), None)
    return out


def _render_pages(real: str, numbers: list[int], dpi: int = PAGE_IMAGE_MAX_DPI) -> list[dict]:
    import pypdfium2

    document = pypdfium2.PdfDocument(real)
    items: list[dict] = []
    try:
        for number in numbers:
            page = document[number - 1]
            width, height = page.get_size()
            scale = min(dpi / 72, PAGE_IMAGE_MAX_SIDE / max(width, height, 1))
            image = page.render(scale=scale).to_pil()
            if max(image.size) > PAGE_IMAGE_MAX_SIDE:
                image.thumbnail((PAGE_IMAGE_MAX_SIDE, PAGE_IMAGE_MAX_SIDE))
            items.append(image_reader.block("image/jpeg", image_reader.encode_jpeg(image)))
            page.close()
    finally:
        document.close()
    return items


def read(state, resolved: Resolved, args: dict) -> dict:
    path = args["path"]
    total = page_count(resolved.real)
    window = _pages(args, total)
    if window is None:
        return render.result(False, f"pages '{args.get('pages')}' is not a valid range such as 3 or 3-4")
    first, last = window
    if total and first > total:
        return render.result(False, f"'{path}' has {total} pages; pages starts past the end")
    if args.get("as") != "images":
        return _read_text(resolved, total, window)
    facts = [f"path: {resolved.virtual}", f"pages: {total}", f"size: {os.path.getsize(resolved.real)}"]
    if args.get("images") is False:
        out = render.result(True, "\n".join([*facts, image_reader.NO_IMAGES_SENTENCE]))
        out["_record"] = (False, None)
        return out
    wanted = list(range(first, last + 1))
    numbers = wanted[:PAGE_IMAGES_MAX_PER_CALL]
    items = _render_pages(resolved.real, numbers)
    kept, _ = image_reader.fit_budget([item["base64"] for item in items])
    items = items[: len(kept)]
    left_out = wanted[len(items):]
    lines = [*facts, f"page images attached: {', '.join(str(n) for n in numbers[: len(items)])}"]
    if left_out:
        lines.append(
            f"{len(left_out)} page(s) left out ({', '.join(str(n) for n in left_out)}); "
            f'ask for them with pages="{left_out[0]}-{left_out[-1]}"'
        )
    out = render.result(True, "\n".join(lines), images=items)
    out["_record"] = (False, None)
    return out
