"""Table preview worker (file store spec R13).

Run as ``python -m app.services.workers.table_preview --mode csv|xlsx --rows N
--columns N --sheets N`` with the file bytes on stdin. Prints one JSON object.
Imports no application settings: it runs in a resource-limited subprocess with
no secrets in its environment.
"""

import argparse
import csv
import io
import json
from collections.abc import Iterable, Iterator, Sequence

from app.services.limited_worker import worker_entry

CELL_MAX_CHARS = 500
TOTAL_CHARS_BUDGET = 4_000_000
NOTE = "Some formulas have no stored result, so their cells appear empty."


class _Budget:
    def __init__(self) -> None:
        self.left = TOTAL_CHARS_BUDGET

    def cell(self, value: object) -> str:
        text = "" if value is None else str(value)
        if len(text) > CELL_MAX_CHARS:
            text = text[:CELL_MAX_CHARS]
        self.left -= len(text)
        return text


def _build_sheet(
    name: str,
    rows_iter: Iterator[Sequence[object]],
    max_rows: int,
    max_cols: int,
    budget: _Budget,
) -> dict:
    """First row is the header; at most ``max_rows`` data rows follow."""
    truncated = False
    header_raw = next(rows_iter, None)
    if header_raw is None:
        return {"name": name, "columns": [], "rows": [], "truncated": False}
    if len(header_raw) > max_cols:
        truncated = True
    width = min(len(header_raw), max_cols)
    body: list[list[str]] = []
    for raw in rows_iter:
        if len(body) >= max_rows or budget.left <= 0:
            truncated = True
            break
        if len(raw) > max_cols:
            truncated = True
        cut = list(raw[:max_cols])
        width = max(width, len(cut))
        body.append([budget.cell(v) for v in cut])
    columns = [budget.cell(v) for v in header_raw[:max_cols]]
    columns += [""] * (width - len(columns))
    rows = [r + [""] * (width - len(r)) for r in body]
    return {"name": name, "columns": columns, "rows": rows, "truncated": truncated}


def _csv_result(data: bytes, max_rows: int, max_cols: int) -> dict:
    text = data.decode("utf-8", errors="replace")
    reader = csv.reader(io.StringIO(text, newline=""))
    sheet = _build_sheet("Sheet1", (row for row in reader), max_rows, max_cols, _Budget())
    return {"ok": True, "sheets": [sheet], "note": None}


def _capped(rows: Iterable[Sequence[object]], limit: int) -> Iterator[Sequence[object]]:
    for i, row in enumerate(rows):
        if i >= limit:
            return
        yield row


def _xlsx_result(data: bytes, max_rows: int, max_cols: int, max_sheets: int) -> dict:
    import openpyxl

    values_wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    formulas_wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        names = values_wb.sheetnames
        budget = _Budget()
        sheets: list[dict] = []
        note = None
        # header + data rows + one more to learn whether the sheet continues
        scan = max_rows + 2
        for name in names[:max_sheets]:
            value_rows = [
                tuple(r[:max_cols + 1])
                for r in _capped(values_wb[name].iter_rows(values_only=True), scan)
            ]
            formula_rows = [
                tuple(r[:max_cols + 1])
                for r in _capped(formulas_wb[name].iter_rows(values_only=True), scan)
            ]
            for vrow, frow in zip(value_rows[: max_rows + 1], formula_rows):
                for v, f in zip(vrow[:max_cols], frow[:max_cols]):
                    if v is None and isinstance(f, str) and f.startswith("="):
                        note = NOTE
            sheets.append(_build_sheet(name, iter(value_rows), max_rows, max_cols, budget))
        if len(names) > max_sheets and sheets:
            sheets[-1]["truncated"] = True
        return {"ok": True, "sheets": sheets, "note": note}
    finally:
        values_wb.close()
        formulas_wb.close()


def main(data: bytes, argv: Sequence[str]) -> bytes:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["csv", "xlsx"], required=True)
    parser.add_argument("--rows", type=int, required=True)
    parser.add_argument("--columns", type=int, required=True)
    parser.add_argument("--sheets", type=int, required=True)
    args = parser.parse_args(list(argv))
    try:
        if args.mode == "csv":
            result = _csv_result(data, args.rows, args.columns)
        else:
            result = _xlsx_result(data, args.rows, args.columns, args.sheets)
    except MemoryError:
        raise
    except Exception:
        result = {"ok": False, "error": "invalid"}
    return json.dumps(result).encode()


if __name__ == "__main__":
    worker_entry(main)
