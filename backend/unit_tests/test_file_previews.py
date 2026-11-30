"""CSV and XLSX table previews built in a resource-limited worker (file store spec R13)."""

import asyncio
import io
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import openpyxl
import pytest

from app.config import get_settings
from app.services import file_previews
from app.services.file_previews import (
    PreviewBusy,
    PreviewFailed,
    PreviewRejected,
    build_table_preview,
)
from app.services.limited_worker import WorkerFailed
from unit_tests.file_samples import zip_bytes, zip_with_lying_count

CSV = "text/csv"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
settings = get_settings()
BACKEND_DIR = Path(__file__).resolve().parent.parent
NOTE = "Some formulas have no stored result, so their cells appear empty."


def _workbook_bytes(wb: openpyxl.Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _rewrite(data: bytes, part: str, fn) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            content = src.read(info.filename)
            if info.filename == part:
                content = fn(content)
            dst.writestr(info.filename, content)
    return out.getvalue()


async def test_csv_preview_caps_rows_and_columns_and_marks_truncated():
    lines = [",".join(f"c{c}" for c in range(60))]
    lines += [",".join(str(r * 100 + c) for c in range(60)) for r in range(300)]
    result = await build_table_preview("\n".join(lines).encode(), CSV)
    (sheet,) = result["sheets"]
    assert len(sheet["columns"]) == 50
    assert sheet["columns"][0] == "c0"
    assert len(sheet["rows"]) == 200
    assert all(len(r) == 50 for r in sheet["rows"])
    assert sheet["truncated"] is True
    assert result["note"] is None


async def test_csv_preview_returns_strings_only():
    result = await build_table_preview(b"a,b\n1,\n2.5,x\n", CSV)
    (sheet,) = result["sheets"]
    assert sheet["columns"] == ["a", "b"]
    assert sheet["rows"] == [["1", ""], ["2.5", "x"]]
    assert sheet["truncated"] is False
    empty = await build_table_preview(b"", CSV)
    assert empty["sheets"][0]["columns"] == []
    assert empty["sheets"][0]["rows"] == []


async def test_xlsx_preview_returns_each_sheet_with_caps():
    wb = openpyxl.Workbook()
    wb.active.title = "s0"
    for i in range(1, 12):
        wb.create_sheet(f"s{i}")
    big = wb["s0"]
    for r in range(1, 251):
        big.append([f"v{r}-{c}" for c in range(60)])
    wb["s1"].append(["x", "y"])
    wb["s1"].append([1, 2])
    result = await build_table_preview(_workbook_bytes(wb), XLSX)
    sheets = result["sheets"]
    assert len(sheets) == 10
    assert [s["name"] for s in sheets] == [f"s{i}" for i in range(10)]
    assert len(sheets[0]["columns"]) == 50
    assert len(sheets[0]["rows"]) == 200
    assert sheets[0]["truncated"] is True
    assert sheets[1]["columns"] == ["x", "y"]
    assert sheets[1]["rows"] == [["1", "2"]]
    assert sheets[-1]["truncated"] is True


async def test_xlsx_preview_shows_cached_values_not_formulas():
    wb = openpyxl.Workbook()
    wb.active["A1"] = "n"
    wb.active["A2"] = "=1+1"
    raw = _workbook_bytes(wb)

    def add_cache(xml: bytes) -> bytes:
        text = xml.decode()
        fixed = re.sub(r"<f>1\+1</f>\s*(<v\s*/>|<v></v>)", "<f>1+1</f><v>2</v>", text)
        assert fixed != text
        return fixed.encode()

    data = _rewrite(raw, "xl/worksheets/sheet1.xml", add_cache)
    result = await build_table_preview(data, XLSX)
    assert result["sheets"][0]["rows"] == [["2"]]
    assert result["note"] is None


async def test_xlsx_formula_without_a_cached_value_is_empty_with_a_note():
    wb = openpyxl.Workbook()
    wb.active["A1"] = "n"
    wb.active["A2"] = "=1+1"
    result = await build_table_preview(_workbook_bytes(wb), XLSX)
    assert result["sheets"][0]["rows"] == [[""]]
    assert result["note"] == NOTE


async def test_cell_text_is_truncated_to_500_characters():
    result = await build_table_preview(b"h\n" + b"x" * 900 + b"\n", CSV)
    assert result["sheets"][0]["rows"] == [["x" * 500]]


async def test_csv_with_a_field_over_the_csv_limit_is_invalid():
    with pytest.raises(PreviewRejected):
        await build_table_preview(b"h\n" + b"x" * 200_000 + b"\n", CSV)


async def test_xlsx_missing_workbook_part_is_invalid():
    data = zip_bytes(
        {
            "[Content_Types].xml": b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
            "xl/worksheets/sheet1.xml": b"<worksheet/>",
        }
    )
    with pytest.raises(PreviewRejected):
        await build_table_preview(data, XLSX)


async def test_preview_is_busy_when_the_worker_cap_is_taken(monkeypatch):
    monkeypatch.setattr(file_previews, "_SEMAPHORE", asyncio.Semaphore(0))
    monkeypatch.setattr(settings, "PREVIEW_WORKER_WALL_SECONDS", 0.05)

    async def boom(*a, **k):
        raise AssertionError("worker must not run")

    monkeypatch.setattr(file_previews, "run_worker", boom)
    with pytest.raises(PreviewBusy):
        await build_table_preview(b"a\n1\n", CSV)


async def test_xlsx_with_a_doctype_entity_is_rejected_as_invalid():
    wb = openpyxl.Workbook()
    wb.active["A1"] = "x"
    raw = _workbook_bytes(wb)

    def add_doctype(xml: bytes) -> bytes:
        text = xml.decode()
        head, _, rest = text.partition("?>")
        return (head + '?><!DOCTYPE x [<!ENTITY a "b">]>' + rest).encode()

    data = _rewrite(raw, "xl/workbook.xml", add_doctype)
    with pytest.raises(PreviewRejected):
        await build_table_preview(data, XLSX)


async def test_zip_bomb_xlsx_is_rejected_before_the_worker_runs(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("worker must not run")

    monkeypatch.setattr(file_previews, "run_worker", boom)
    with pytest.raises(PreviewRejected):
        await build_table_preview(zip_with_lying_count(10_050), XLSX)


async def test_corrupt_xlsx_is_rejected():
    with pytest.raises(PreviewRejected):
        await build_table_preview(b"PK\x03\x04junk", XLSX)


async def test_a_worker_limit_failure_is_a_rejection_and_a_crash_is_a_failure(monkeypatch):
    async def limit(*a, **k):
        raise WorkerFailed("limit", "cpu")

    async def crash(*a, **k):
        raise WorkerFailed("crash", "exit 1")

    monkeypatch.setattr(file_previews, "run_worker", limit)
    with pytest.raises(PreviewRejected):
        await build_table_preview(b"a\n1\n", CSV)
    monkeypatch.setattr(file_previews, "run_worker", crash)
    with pytest.raises(PreviewFailed):
        await build_table_preview(b"a\n1\n", CSV)


def test_the_worker_import_chain_does_not_import_app_config():
    code = "import sys, app.services.workers.table_preview; print('app.config' not in sys.modules)"
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(BACKEND_DIR)}
    out = subprocess.run(
        [sys.executable, "-s", "-c", code], env=env, cwd=BACKEND_DIR, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "True"
