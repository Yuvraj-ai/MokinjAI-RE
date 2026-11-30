"""XLSX, DOCX and PPTX readers.

Standard library at import time; every library import happens inside a function
(the libraries exist only in the sandbox image). `readers.library_read` runs the
archive pre-check first and turns any exception into one plain sentence, so
nothing here has to guard against a corrupt file.
"""

from __future__ import annotations

import re

from .. import render
from ..limits import TABLE_CELL_CAP
from ..paths import Resolved
from . import text as text_reader

_XLSX_DEFAULT_ROWS = 100
_XLSX_DEFAULT_COLS = 26
_CELL_REF = re.compile(r"^[A-Z]+(\d+) \|")


def _cut(value: str) -> tuple[str, bool]:
    return text_reader._cap_line(value)


# -- XLSX ------------------------------------------------------------------ #


def _dimension(sheet) -> str:
    try:
        return sheet.calculate_dimension()
    except ValueError:
        return sheet.calculate_dimension(force=True)


def sheet_summaries(real: str) -> list[str]:
    """`Name (A1:F20)` for each sheet, via a read-only workbook."""
    import openpyxl

    workbook = openpyxl.load_workbook(real, read_only=True)
    try:
        return [f"{name} ({_dimension(workbook[name])})" for name in workbook.sheetnames]
    finally:
        workbook.close()


def _bounds(dimension: str) -> tuple[int, int, int, int]:
    """(min_col, min_row, max_col, max_row) of a used range, zeros when empty."""
    from openpyxl.utils import range_boundaries

    try:
        low_col, low_row, high_col, high_row = range_boundaries(dimension)
    except (ValueError, TypeError):
        return 0, 0, 0, 0
    return low_col or 0, low_row or 0, high_col or 0, high_row or 0


def _window(args: dict, used: tuple[int, int, int, int]) -> tuple[int, int, int, int, bool]:
    from openpyxl.utils import range_boundaries

    offset, limit = text_reader.window(args)
    requested = args.get("range")
    if requested:
        low_col, low_row, high_col, high_row = range_boundaries(str(requested).replace("$", ""))
        low_col = low_col or 1
        low_row = low_row or 1
        high_col = high_col or low_col + _XLSX_DEFAULT_COLS - 1
        high_row = high_row or low_row + _XLSX_DEFAULT_ROWS - 1
    else:
        low_col, low_row = 1, offset
        high_col = _XLSX_DEFAULT_COLS
        high_row = offset + min(limit, _XLSX_DEFAULT_ROWS) - 1
    high_col = min(high_col, low_col + TABLE_CELL_CAP - 1)
    columns = high_col - low_col + 1
    allowed = max(TABLE_CELL_CAP // columns, 1)
    squeezed = high_row - low_row + 1 > allowed
    if squeezed:
        high_row = low_row + allowed - 1
    return low_col, low_row, high_col, high_row, squeezed


def _shown(value) -> str:
    return "" if value is None else str(value).replace("\r", "").replace("\n", "\\n")


def read_xlsx(state, resolved: Resolved, args: dict) -> dict:
    import openpyxl
    from openpyxl.utils import get_column_letter

    path = args["path"]
    try:
        low_col, low_row, high_col, high_row, squeezed = _window(args, (0, 0, 0, 0))
    except ValueError:
        return render.result(False, f"range '{args.get('range')}' is not a valid A1 range such as A1:F20")
    formulas = openpyxl.load_workbook(resolved.real, read_only=True)
    cached = openpyxl.load_workbook(resolved.real, read_only=True, data_only=True)
    try:
        names = formulas.sheetnames
        sheet = args.get("sheet") or (names[0] if names else None)
        if sheet not in names:
            return render.result(False, f"'{path}' has no sheet '{sheet}'. Sheets: {', '.join(names) or 'none'}")
        summaries = [f"{name} ({_dimension(formulas[name])})" for name in names]
        used = _bounds(_dimension(formulas[sheet]))
        used_rows = used[3]
        lines: list[str] = []
        cut_any = False
        rows_f = formulas[sheet].iter_rows(min_row=low_row, max_row=high_row, min_col=low_col, max_col=high_col)
        rows_v = cached[sheet].iter_rows(min_row=low_row, max_row=high_row, min_col=low_col, max_col=high_col)
        for row_index, (row_f, row_v) in enumerate(zip(rows_f, rows_v)):
            for col_index, (cell_f, cell_v) in enumerate(zip(row_f, row_v)):
                value = cell_f.value
                if value is None:
                    continue
                ref = f"{get_column_letter(low_col + col_index)}{low_row + row_index}"
                if isinstance(value, str) and value.startswith("="):
                    line = f"{ref} | {_shown(cell_v.value)} | {_shown(value)}"
                else:
                    line = f"{ref} | {_shown(value)}"
                line, cut = _cut(line)
                cut_any = cut_any or cut
                lines.append(line)
    finally:
        formulas.close()
        cached.close()
    head = [f"sheets: {', '.join(summaries)}", f"sheet: {sheet}", f"range: {get_column_letter(low_col)}{low_row}:{get_column_letter(high_col)}{high_row}"]
    keep = render.fit(lines) if lines else 0
    last_row = min(high_row, used_rows) if used_rows else 0
    if keep < len(lines):
        last_row = int(_CELL_REF.match(lines[keep]).group(1)) - 1
    nxt = None
    if used_rows and last_row < used_rows:
        nxt = f'read_file(path="{resolved.virtual}", sheet="{sheet}", offset={last_row + 1})'
    first = low_row if used_rows else 0
    foot = render.footer(first, max(last_row, 0), used_rows, "rows", next_call=nxt)
    body = lines[:keep] if lines else ["(no cells with values in this range)"]
    out = render.result(True, "\n".join([*head, *body, foot]))
    covers = used_rows == 0 or (
        low_row <= max(used[1], 1) and last_row >= used_rows and low_col <= max(used[0], 1) and high_col >= used[2]
    )
    out["_record"] = (covers and not squeezed and not cut_any and keep == len(lines), None)
    return out


# -- DOCX ------------------------------------------------------------------ #


def read_docx(state, resolved: Resolved, args: dict) -> dict:
    import docx

    document = docx.Document(resolved.real)
    offset, limit = text_reader.window(args)
    paragraphs = document.paragraphs
    total = len(paragraphs)
    cut_any = False
    lines: list[str] = []
    for index in range(offset, min(offset + limit, total + 1)):
        paragraph = paragraphs[index - 1]
        try:
            style = paragraph.style.name
        except Exception:  # noqa: BLE001 - a missing style table is not a failure
            style = "Normal"
        line, cut = _cut(f"[p{index}] ({style}) {paragraph.text}")
        cut_any = cut_any or cut
        lines.append(line)
    reaches_end = offset + len(lines) - 1 >= total
    if reaches_end:
        for number, table in enumerate(document.tables, start=1):
            lines.append(f"[table {number}]")
            for row in table.rows:
                row_text, cut = _cut(" | ".join(cell.text.replace("\n", " ") for cell in row.cells))
                cut_any = cut_any or cut
                lines.append(row_text)
    if not lines:
        out = render.result(True, render.footer(0, 0, total, "paragraphs", next_call=None))
        out["_record"] = (offset == 1, None)
        return out
    keep = render.fit(lines)
    shown_paragraphs = min(keep, max(min(offset + limit - 1, total) - offset + 1, 0))
    last = offset + shown_paragraphs - 1
    nxt = None if last >= total and keep == len(lines) else f'read_file(path="{resolved.virtual}", offset={last + 1})'
    foot = render.footer(offset, last, total, "paragraphs", next_call=nxt)
    out = render.result(True, "\n".join([*lines[:keep], foot]))
    out["_record"] = (offset == 1 and last >= total and keep == len(lines) and not cut_any, None)
    return out


# -- PPTX ------------------------------------------------------------------ #


def _slide_block(number: int, slide) -> tuple[str, bool]:
    title_shape = slide.shapes.title
    title = title_shape.text_frame.text.strip() if title_shape is not None and title_shape.has_text_frame else ""
    lines = [f"[slide {number}] {title}".rstrip()]
    for shape in slide.shapes:
        if shape is title_shape:
            continue
        if shape.has_text_frame and shape.text_frame.text.strip():
            lines.append("  " + shape.text_frame.text.strip().replace("\n", " / "))
        if getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                lines.append("  " + " | ".join(cell.text.replace("\n", " ") for cell in row.cells))
    if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
        notes = slide.notes_slide.notes_text_frame.text.strip()
        if notes:
            lines.append("  notes: " + notes.replace("\n", " / "))
    cut_any = False
    capped = []
    for line in lines:
        line, cut = _cut(line)
        cut_any = cut_any or cut
        capped.append(line)
    return "\n".join(capped), cut_any


def read_pptx(state, resolved: Resolved, args: dict) -> dict:
    import pptx

    presentation = pptx.Presentation(resolved.real)
    offset, limit = text_reader.window(args)
    slides = list(presentation.slides)
    total = len(slides)
    blocks: list[str] = []
    cut_any = False
    for index in range(offset, min(offset + limit, total + 1)):
        block, cut = _slide_block(index, slides[index - 1])
        cut_any = cut_any or cut
        blocks.append(block)
    if not blocks:
        out = render.result(True, render.footer(0, 0, total, "slides", next_call=None))
        out["_record"] = (offset == 1, None)
        return out
    keep = render.fit(blocks)
    last = offset + keep - 1
    nxt = None if last >= total else f'read_file(path="{resolved.virtual}", offset={last + 1})'
    foot = render.footer(offset, last, total, "slides", next_call=nxt)
    out = render.result(True, "\n".join([*blocks[:keep], foot]))
    out["_record"] = (offset == 1 and last >= total and not cut_any, None)
    return out
