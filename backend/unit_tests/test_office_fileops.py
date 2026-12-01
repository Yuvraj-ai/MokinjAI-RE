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


# -- office_finish and office_cleanup (hand-made launcher output) -------------- #

import shutil  # noqa: E402

from app.services.sandbox.fileops import dispatch as dispatch_module  # noqa: E402
from app.services.sandbox.fileops import validate as validate_module  # noqa: E402
from unit_tests.office_helpers import load_module  # noqa: E402


def _good_xlsx(tmp_path, cells=None) -> bytes:
    from unit_tests.office_helpers import make_xlsx_xml

    path = tmp_path / "gen.xlsx"
    make_xlsx_xml(str(path), cells or [("A1", "n", "1+1", 2)])
    return path.read_bytes()


def _prepare(state, mode, path, **extra):
    out = office.prepare(state, {"mode": mode, "path": path, **extra})
    assert out["ok"] is True, out["text"]
    return out["office"]["job"]


def _launcher_out(state, job, name, data):
    with open(os.path.join(state.office_dir, job, "out", name), "wb") as handle:
        handle.write(data)


def _tree_gone(state, job) -> bool:
    return not any(n.startswith(job) for n in os.listdir(state.office_dir))


def test_finish_recalculate_replaces_the_working_copy(state, tmp_path):
    _put(state, "book.xlsx", _xlsx_bytes())
    job = _prepare(state, "recalculate", "book.xlsx")
    good = _good_xlsx(tmp_path)
    _launcher_out(state, job, "input.xlsx", good)
    out = office.finish(state, {"job": job, "mode": "recalculate", "path": "book.xlsx"})
    assert out["ok"] is True, out["text"]
    assert "recalculated 'book.xlsx'" in out["text"]
    assert _tree_gone(state, job)
    assert os.listdir(state.output_dir) == ["book.xlsx"]
    with open(os.path.join(state.output_dir, "book.xlsx"), "rb") as handle:
        assert handle.read() == good


def test_finish_from_a_library_input_makes_a_copy(state, tmp_path):
    original = _xlsx_bytes()
    _put(state, "lib.xlsx", original, where="data")
    job = _prepare(state, "recalculate", "lib.xlsx")
    _launcher_out(state, job, "input.xlsx", _good_xlsx(tmp_path))
    out = office.finish(state, {"job": job, "mode": "recalculate", "path": "lib.xlsx"})
    assert out["ok"] is True, out["text"]
    assert os.listdir(state.output_dir) == ["lib (2).xlsx"]
    assert "'lib (2).xlsx' is a copy; the original is unchanged" in out["text"]
    with open(os.path.join(state.data_dir, "lib.xlsx"), "rb") as handle:
        assert handle.read() == original


def test_finish_rejects_an_invalid_converted_file(state):
    original = _xlsx_bytes()
    _put(state, "book.xlsx", original)
    job = _prepare(state, "recalculate", "book.xlsx")
    _launcher_out(state, job, "input.xlsx", b"junk")
    out = office.finish(state, {"job": job, "mode": "recalculate", "path": "book.xlsx"})
    assert out["ok"] is False
    assert _tree_gone(state, job)
    assert os.listdir(state.output_dir) == ["book.xlsx"]
    with open(os.path.join(state.output_dir, "book.xlsx"), "rb") as handle:
        assert handle.read() == original


def test_finish_without_an_output_file(state):
    _put(state, "book.xlsx", _xlsx_bytes())
    job = _prepare(state, "recalculate", "book.xlsx")
    out = office.finish(state, {"job": job, "mode": "recalculate", "path": "book.xlsx"})
    assert out["ok"] is False
    assert "LibreOffice produced no output" in out["text"]
    assert _tree_gone(state, job)


def test_finish_refuses_a_symlinked_output(state):
    _put(state, "book.xlsx", _xlsx_bytes())
    job = _prepare(state, "recalculate", "book.xlsx")
    os.symlink("/etc/hostname", os.path.join(state.office_dir, job, "out", "input.xlsx"))
    out = office.finish(state, {"job": job, "mode": "recalculate", "path": "book.xlsx"})
    assert out["ok"] is False
    assert os.listdir(state.output_dir) == ["book.xlsx"]
    assert _tree_gone(state, job)


def test_finish_convert_uses_a_new_name(state, monkeypatch):
    monkeypatch.setattr(validate_module, "_reopen_ooxml", lambda real, family: None)
    original = ole_bytes()
    _put(state, "old.doc", original)
    for expected in ("old.docx", "old (2).docx"):
        job = _prepare(state, "convert", "old.doc", to="docx")
        _launcher_out(state, job, "input.docx", _docx_bytes())
        out = office.finish(state, {"job": job, "mode": "convert", "path": "old.doc", "to": "docx"})
        assert out["ok"] is True, out["text"]
        assert f"'{expected}'" in out["text"]
    assert sorted(os.listdir(state.output_dir)) == ["old (2).docx", "old.doc", "old.docx"]
    with open(os.path.join(state.output_dir, "old.doc"), "rb") as handle:
        assert handle.read() == original


def test_finish_reports_errors_dropped_features_and_ods(state, tmp_path):
    cells = [("A1", "e", "1/0", "#DIV/0!"), ("B1", "n", "1+1", 2), ("C1", "n", "3+3", None)]
    _put(state, "book.xlsx", _xlsx_bytes({"xl/slicers/slicer1.xml": b"<x/>"}))
    job = _prepare(state, "recalculate", "book.xlsx")
    _launcher_out(state, job, "input.xlsx", _good_xlsx(tmp_path, cells))
    out = office.finish(state, {"job": job, "mode": "recalculate", "path": "book.xlsx"})
    assert out["ok"] is True, out["text"]
    text = out["text"]
    assert "formula cells: 3; cells with errors: 1" in text
    assert "  Sheet1!A1: #DIV/0!" in text
    assert "formulas with no cached value: 1" in text
    assert "LibreOffice dropped: slicers" in text

    _put(state, "sheet.ods", _odf())
    job = _prepare(state, "recalculate", "sheet.ods")
    _launcher_out(state, job, "input.ods", _odf())
    ods = office.finish(state, {"job": job, "mode": "recalculate", "path": "sheet.ods"})
    assert ods["ok"] is True, ods["text"]
    assert "cell scan is for xlsx only" in ods["text"]
    assert "'sheet (2).ods'" in ods["text"]
    with open(os.path.join(state.output_dir, "sheet.ods"), "rb") as handle:
        assert handle.read() == _odf()


@pytest.mark.parametrize("job", ["../x", "ABC", "0123456789abcdef", "0123456789abcdef\n"])
def test_finish_unknown_or_invalid_job(state, job):
    out = office.finish(state, {"job": job, "mode": "recalculate", "path": "x.xlsx"})
    assert out["ok"] is False
    if not re.fullmatch(office.JOB_ID, job):
        assert office.cleanup(state, {"job": job})["ok"] is False


def test_cleanup_removes_the_tree_and_warns_about_leftovers(state, monkeypatch):
    _put(state, "book.xlsx", _xlsx_bytes())
    job = _prepare(state, "recalculate", "book.xlsx")
    os.mkdir(os.path.join(state.office_dir, job + ".profile"))
    os.mkdir(os.path.join(state.office_dir, job + ".tmp"))
    out = office.cleanup(state, {"job": job})
    assert out["ok"] is True
    assert _tree_gone(state, job)
    assert "could not remove" not in out["text"]

    job = _prepare(state, "recalculate", "book.xlsx")
    os.mkdir(os.path.join(state.office_dir, job + ".profile"))
    real = shutil.rmtree

    def failing(path, *a, **k):
        if str(path).endswith(".profile"):
            raise PermissionError("owned by the launcher")
        return real(path, *a, **k)

    monkeypatch.setattr(shutil, "rmtree", failing)
    out = office.cleanup(state, {"job": job})
    assert out["ok"] is True
    assert "could not remove" in out["text"]
    assert not os.path.exists(os.path.join(state.office_dir, job))
    assert os.path.exists(os.path.join(state.office_dir, job + ".profile"))


def test_office_finish_in_persist_mode_goes_through_finish_call(state, tmp_path):
    from app.services.sandbox.fileops.paths import Resolved

    _put(state, "book.xlsx", _xlsx_bytes())
    state.ledger.record_write(
        Resolved("book.xlsx", os.path.join(state.output_dir, "book.xlsx"), "output", True, False),
        read_complete=True,
        ranges=[],
    )
    state.persist_output = True
    job = _prepare(state, "recalculate", "book.xlsx")
    _launcher_out(state, job, "input.xlsx", _good_xlsx(tmp_path))
    out = dispatch_module.dispatch("office_finish", {"job": job, "mode": "recalculate", "path": "book.xlsx"}, state)
    assert out["ok"] is True, out["text"]
    assert [item["name"] for item in out["delivered"]] == ["book.xlsx"]
    assert state.ledger.get("book.xlsx").stale is True

    state.max_files = 0
    job = _prepare(state, "recalculate", "book.xlsx")
    _launcher_out(state, job, "input.xlsx", _good_xlsx(tmp_path, [("A1", "n", "2+2", 4)]))
    out = dispatch_module.dispatch("office_finish", {"job": job, "mode": "recalculate", "path": "book.xlsx"}, state)
    assert [item["name"] for item in out["not_delivered"]] == ["book.xlsx"]


def test_kernel_and_dispatch_agree_on_mutating_ops():
    from pathlib import Path

    kernel = load_module(
        Path(__file__).resolve().parents[1] / "app" / "services" / "sandbox" / "kernel.py", "office_kernel_under_test"
    )
    assert set(kernel.MUTATING_FILEOPS) == dispatch_module.MUTATING_OPS


# -- office_finish, render ---------------------------------------------------- #


def _jpeg_page(colour=None, size=(300, 400)):
    """A decodable JPEG block; a page with a dark square is not flat, `colour` makes it flat."""
    import base64
    import io

    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, colour or (255, 255, 255))
    if colour is None:
        ImageDraw.Draw(image).rectangle((20, 20, 120, 120), fill=(0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    return {"mime_type": "image/jpeg", "base64": base64.b64encode(buffer.getvalue()).decode("ascii")}


@pytest.fixture
def fake_pdf(monkeypatch):
    """Page count and rasteriser stand-ins (pypdf and pypdfium2 live in the sandbox image only)."""
    from app.services.sandbox.fileops.readers import pdf

    seen = {"total": 6, "colour": None, "calls": []}
    monkeypatch.setattr(pdf, "page_count", lambda real: seen["total"])

    def fake_render(real, numbers, dpi=100):
        seen["calls"].append((list(numbers), dpi))
        return [_jpeg_page(seen["colour"]) for _ in numbers]

    monkeypatch.setattr(pdf, "_render_pages", fake_render)
    return seen


def _render_job(state, name="doc.docx"):
    _put(state, name, _docx_bytes() if name.endswith("docx") else _xlsx_bytes())
    job = _prepare(state, "render", name)
    _launcher_out(state, job, "input.pdf", b"%PDF-1.4\n%%EOF\n")
    return job


def _finish_render(state, job, path="doc.docx", **extra):
    return office.finish(state, {"job": job, "mode": "render", "path": path, **extra})


def test_render_pages_dpi_changes_the_pixel_size(monkeypatch):
    import base64
    import io
    import sys
    import types

    from PIL import Image

    from app.services.sandbox.fileops.readers import pdf

    class _Bitmap:
        def __init__(self, scale):
            self.scale = scale

        def to_pil(self):
            return Image.new("RGB", (int(595 * self.scale), int(842 * self.scale)), (255, 255, 255))

    class _Page:
        def get_size(self):
            return 595, 842

        def render(self, scale):
            return _Bitmap(scale)

        def close(self):
            pass

    class _Doc:
        def __init__(self, real):
            pass

        def __getitem__(self, index):
            return _Page()

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "pypdfium2", types.SimpleNamespace(PdfDocument=_Doc))

    def width(block):
        return Image.open(io.BytesIO(base64.b64decode(block["base64"]))).size[0]

    low = width(pdf._render_pages("x.pdf", [1], dpi=36)[0])
    high = width(pdf._render_pages("x.pdf", [1], dpi=150)[0])
    default = width(pdf._render_pages("x.pdf", [1])[0])
    assert low < high
    assert default == high  # the existing default (PAGE_IMAGE_MAX_DPI) is unchanged


def test_render_returns_at_most_four_pages_with_the_next_call(state, fake_pdf):
    job = _render_job(state)
    out = _finish_render(state, job)
    assert out["ok"] is True, out["text"]
    assert len(out["images"]) == 4
    assert {block["mime_type"] for block in out["images"]} == {"image/jpeg"}
    assert "pages: 1-4 of 6" in out["text"]
    assert 'pages="5-6"' in out["text"]
    assert fake_pdf["calls"] == [([1, 2, 3, 4], 100)]


def test_render_pages_argument(state, fake_pdf):
    out = _finish_render(state, _render_job(state), pages="2-3")
    assert out["ok"] is True and len(out["images"]) == 2
    assert "pages: 2-3 of 6" in out["text"]
    out = _finish_render(state, _render_job(state), pages="9")
    assert out["ok"] is False and "has 6 pages" in out["text"]
    out = _finish_render(state, _render_job(state), pages="x")
    assert out["ok"] is False and "pages" in out["text"]
    assert _office_empty(state)


def test_render_dpi_clamp_is_stated(state, fake_pdf):
    out = _finish_render(state, _render_job(state), dpi=300)
    assert "dpi limited to 150" in out["text"]
    assert fake_pdf["calls"][-1][1] == 150
    out = _finish_render(state, _render_job(state), dpi=10)
    assert "limited to 36" in out["text"]
    assert fake_pdf["calls"][-1][1] == 36
    out = _finish_render(state, _render_job(state), dpi=120)
    assert "limited" not in out["text"]
    assert fake_pdf["calls"][-1][1] == 120


def test_render_blank_is_a_renderer_failure(state, fake_pdf):
    fake_pdf["colour"] = (255, 255, 255)
    out = _finish_render(state, _render_job(state))
    assert out["ok"] is False
    assert out["text"].startswith("the render is blank")
    assert out["images"] == []


def test_render_without_a_pdf_or_with_a_symlink_is_refused(state, fake_pdf):
    _put(state, "doc.docx", _docx_bytes())
    job = _prepare(state, "render", "doc.docx")
    out = _finish_render(state, job)
    assert out["ok"] is False and "produced no output" in out["text"]
    job = _prepare(state, "render", "doc.docx")
    os.symlink("/etc/hostname", os.path.join(state.office_dir, job, "out", "input.pdf"))
    out = _finish_render(state, job)
    assert out["ok"] is False and out["images"] == []
    assert _office_empty(state)


def test_render_writes_nothing_to_output_and_removes_the_job(state, fake_pdf):
    job = _render_job(state)
    before = sorted(os.listdir(state.output_dir))
    out = _finish_render(state, job)
    assert out["ok"] is True
    assert sorted(os.listdir(state.output_dir)) == before
    assert _office_empty(state)
