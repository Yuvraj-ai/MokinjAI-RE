"""Kernel office fileops, part 1: helpers and `office_prepare` (no LibreOffice)."""

import os
import re
import stat

import pytest

from app.services.sandbox.fileops import office
from app.services.sandbox.fileops.state import RunState
from app.services.sandbox.fileops.validators import FileOpsError

from unit_tests.office_helpers import build_zip, make_xlsx_xml, ole_bytes

XLSX_CT = (
    b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    b"%s</Types>"
)


def _ooxml(main: str, extra: dict[str, bytes] | None = None, content_types: bytes = b"") -> bytes:
    entries = {"[Content_Types].xml": XLSX_CT % content_types, main: b"<x/>"}
    entries.update(extra or {})
    return build_zip(entries)


def _xlsx_bytes(extra=None, content_types=b"") -> bytes:
    return _ooxml("xl/workbook.xml", extra, content_types)


def _docx_bytes() -> bytes:
    return _ooxml("word/document.xml")


def _odf(entries: dict[str, bytes] | None = None) -> bytes:
    body = {"mimetype": b"application/vnd.oasis.opendocument.spreadsheet", "content.xml": b"<x/>"}
    body.update(entries or {})
    return build_zip(body)


@pytest.fixture
def state(tmp_path):
    for name in ("data", "output", "work", "office"):
        (tmp_path / name).mkdir()
    return RunState(
        str(tmp_path / "data"),
        str(tmp_path / "output"),
        str(tmp_path / "work"),
        persist_output=True,
        office_dir=str(tmp_path / "office"),
    )


def _put(state, name: str, data: bytes, where: str = "output") -> None:
    folder = state.output_dir if where == "output" else state.data_dir
    with open(os.path.join(folder, name), "wb") as handle:
        handle.write(data)


def _office_empty(state) -> bool:
    return os.listdir(state.office_dir) == []


# -- helpers ----------------------------------------------------------------- #


def test_office_macros():
    assert office.office_macros(_xlsx_bytes({"xl/vbaProject.bin": b"x"})) is True
    assert office.office_macros(_xlsx_bytes(content_types=b'<Override ContentType="application/vnd.ms-excel.sheet.macroEnabled.main+xml"/>')) is True
    assert office.office_macros(ole_bytes(vba=True)) is True
    assert office.office_macros(_odf({"Basic/Standard/Module1.xml": b"<x/>"})) is True
    assert office.office_macros(_odf({"Scripts/python/x.py": b"print(1)"})) is True
    assert office.office_macros(_xlsx_bytes()) is False
    assert office.office_macros(_odf()) is False
    assert office.office_macros(ole_bytes()) is False
    assert office.office_macros(b"random bytes here") is False


def test_dropped_features():
    before = ["xl/slicers/slicer1.xml", "xl/drawings/drawing1.xml", "xl/workbook.xml"]
    assert office.dropped_features(before, ["xl/workbook.xml"]) == ["slicers", "shapes or images"]
    assert office.dropped_features(before, ["xl/workbook.xml", "xl/drawings/drawing1.xml"]) == ["slicers"]
    assert office.dropped_features(before, before) == []
    assert office.dropped_features(
        ["xl/slicerCaches/c.xml", "xl/charts/chart1.xml", "xl/pivotTables/p.xml"], []
    ) == ["slicers", "charts", "pivot tables"]


def test_scan_workbook_lists_errors_and_missing_cached_values(tmp_path):
    path = tmp_path / "book.xlsx"
    make_xlsx_xml(
        path,
        [
            ("A1", "e", "1/0", "#DIV/0!"),
            ("B1", "n", "1+1", 2),
            ("C1", "n", "SUM(B1:B1)", None),
        ],
    )
    report = office.scan_workbook(str(path))
    assert report.formula_cells == 3
    assert report.errors == [("Sheet1", "A1", "#DIV/0!")]
    assert [(s, c) for s, c, _ in report.missing] == [("Sheet1", "C1")]
    assert report.missing[0][2].startswith("=")
    assert report.truncated is False
    assert office.scan_workbook(str(path), max_cells=2).truncated is True


# -- refusals ---------------------------------------------------------------- #


def _refusal_cases():
    zip_ok = _xlsx_bytes()
    return [
        ("encrypted", "a.xlsx", ole_bytes(encrypted=True), "encrypted", {}),
        ("xlsm", "a.xlsx", _xlsx_bytes({"xl/vbaProject.bin": b"x"}), "macro", {}),
        ("ole-vba", "a.xls", ole_bytes(vba=True), "macro", {}),
        ("odf-basic", "a.ods", _odf({"Basic/Standard/Module1.xml": b"<x/>"}), "macro", {}),
        ("zip-ratio", "a.xlsx", zip_ok, "archive", {"zip": True}),
        ("too-large", "a.xlsx", zip_ok, "too large", {"limit": 10}),
        ("empty", "a.xlsx", b"", "empty", {}),
        ("pdf", "a.xlsx", b"%PDF-1.7\n%%EOF", "PDF", {}),
    ]


@pytest.mark.parametrize("label,name,data,word,knobs", _refusal_cases(), ids=lambda v: v if isinstance(v, str) and len(v) < 12 else "")
def test_prepare_refuses(state, monkeypatch, label, name, data, word, knobs):
    _put(state, name, data)
    if knobs.get("zip"):
        def boom(_data):
            raise FileOpsError("zip_ratio", "archive entry compresses implausibly well")

        monkeypatch.setattr(office, "zip_precheck", boom)
    if "limit" in knobs:
        monkeypatch.setattr(office, "OFFICE_INPUT_MAX_BYTES", knobs["limit"])
    out = office.prepare(state, {"mode": "render", "path": name})
    assert out["ok"] is False
    assert word in out["text"]
    assert "office" not in out
    assert _office_empty(state)


def test_prepare_refuses_a_missing_path_a_folder_and_escapes(state):
    os.mkdir(os.path.join(state.output_dir, "sub"))
    cases = [("nope.xlsx", "not found"), ("sub", "folder"), ("../x.xlsx", "inside the sandbox"), ("/etc/passwd", "inside the sandbox")]
    for path, word in cases:
        out = office.prepare(state, {"mode": "render", "path": path})
        assert out["ok"] is False, path
        assert word in out["text"], path
    assert _office_empty(state)


def test_prepare_refuses_an_unknown_mode_and_a_bad_path_argument(state):
    assert office.prepare(state, {"mode": "explode", "path": "a.xlsx"})["ok"] is False
    assert office.prepare(state, {"mode": "render", "path": 5})["ok"] is False
    assert _office_empty(state)


# -- job tree ---------------------------------------------------------------- #


def test_prepare_creates_the_job_tree(state):
    data = _xlsx_bytes()
    _put(state, "book.xlsx", data)
    old = os.umask(0o077)
    try:
        out = office.prepare(state, {"mode": "recalculate", "path": "book.xlsx"})
    finally:
        os.umask(old)
    assert out["ok"] is True
    info = out["office"]
    assert re.fullmatch(office.JOB_ID, info["job"])
    assert {k: v for k, v in info.items() if k != "job"} == {
        "source": "input.xlsx",
        "target": "xlsx",
        "mode": "recalculate",
    }
    job = os.path.join(state.office_dir, info["job"])
    copy = os.path.join(job, "in", "input.xlsx")
    with open(copy, "rb") as handle:
        assert handle.read() == data
    mode = lambda p: stat.S_IMODE(os.stat(p).st_mode)  # noqa: E731
    assert mode(copy) == 0o644
    assert mode(job) == 0o755
    assert mode(os.path.join(job, "in")) == 0o755
    assert mode(os.path.join(job, "out")) == 0o777
    assert os.listdir(state.office_dir) == [info["job"]]
    assert not os.path.exists(job + ".profile")
    assert not os.path.exists(job + ".tmp")


@pytest.mark.parametrize(
    "name,to,ok,word",
    [
        ("a.doc", "xlsx", False, "docx"),
        ("a.docx", "docx", False, "already"),
        ("a.csv", "xlsx", False, "docx"),
        ("a.xls", "xlsx", True, ""),
        ("a.ods", "xlsx", True, ""),
    ],
)
def test_prepare_convert_pairs(state, name, to, ok, word):
    ole = name.endswith((".doc", ".xls"))
    data = ole_bytes() if ole else (_odf() if name.endswith(".ods") else (_docx_bytes() if name.endswith(".docx") else b"a,b\n1,2\n"))
    _put(state, name, data)
    out = office.prepare(state, {"mode": "convert", "path": name, "to": to})
    assert out["ok"] is ok, out["text"]
    if ok:
        assert out["office"]["source"] == "input." + name.rsplit(".", 1)[1]
        assert out["office"]["target"] == to
        assert out["office"]["mode"] == "convert"
    else:
        assert word in out["text"]
        assert _office_empty(state)


def test_prepare_recalculate_and_convert_need_persist_mode(state):
    _put(state, "a.xlsx", _xlsx_bytes())
    state.persist_output = False
    for args in ({"mode": "recalculate", "path": "a.xlsx"}, {"mode": "convert", "path": "a.xlsx", "to": "xlsx"}):
        out = office.prepare(state, args)
        assert out["ok"] is False
        assert "Document output" in out["text"]
    assert _office_empty(state)
    out = office.prepare(state, {"mode": "render", "path": "a.xlsx"})
    assert out["ok"] is True
    assert out["office"]["mode"] == "render_pdf"
    assert out["office"]["target"] == "pdf"


def _three_sheets(path) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.title = "First"
    data = wb.create_sheet("Data")
    wb.create_sheet("Last")
    for row in range(1, 8):
        for col in range(1, 5):
            data.cell(row, col, row * col)
    wb.save(path)


def test_prepare_render_sheet_and_range(state):
    import openpyxl

    path = os.path.join(state.output_dir, "wb.xlsx")
    _three_sheets(path)
    out = office.prepare(state, {"mode": "render", "path": "wb.xlsx", "sheet": "Data", "range": "A1:C5"})
    assert out["ok"] is True, out["text"]
    copy = os.path.join(state.office_dir, out["office"]["job"], "in", "input.xlsx")
    wb = openpyxl.load_workbook(copy)
    assert wb["First"].sheet_state == "hidden"
    assert wb["Last"].sheet_state == "hidden"
    assert wb["Data"].sheet_state == "visible"
    assert "A1:C5" in wb["Data"].print_area.replace("$", "")
    with open(path, "rb") as original:
        assert openpyxl.load_workbook(path)["First"].sheet_state == "visible"
        assert original.read(2) == b"PK"
    before = set(os.listdir(state.office_dir))
    for args in (
        {"mode": "render", "path": "wb.xlsx", "sheet": "Nope"},
        {"mode": "render", "path": "wb.xlsx", "sheet": "Data", "range": "A1-C5"},
    ):
        refused = office.prepare(state, args)
        assert refused["ok"] is False
    _put(state, "d.docx", _docx_bytes())
    docx = office.prepare(state, {"mode": "render", "path": "d.docx", "sheet": "Data"})
    assert docx["ok"] is False
    assert "xlsx" in docx["text"]
    assert set(os.listdir(state.office_dir)) == before


def test_prepare_render_without_images_starts_nothing(state):
    _put(state, "a.xlsx", _xlsx_bytes())
    out = office.prepare(state, {"mode": "render", "path": "a.xlsx", "images": False})
    assert out["ok"] is True
    assert "cannot see images" in out["text"]
    assert "office" not in out
    assert _office_empty(state)


def test_job_ids_are_16_hex_and_unique(state):
    _put(state, "a.xlsx", _xlsx_bytes())
    ids = []
    for _ in range(50):
        out = office.prepare(state, {"mode": "render", "path": "a.xlsx"})
        ids.append(out["office"]["job"])
    assert len(set(ids)) == 50
    assert all(re.fullmatch(office.JOB_ID, i) for i in ids)
