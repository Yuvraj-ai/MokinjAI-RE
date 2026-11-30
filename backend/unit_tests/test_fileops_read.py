"""Tests for the fileops text and CSV readers and the single recording point."""

import io
import zipfile

import pytest

from app.services.sandbox.fileops import readers, render
from app.services.sandbox.fileops.state import RunState


@pytest.fixture
def state(tmp_path):
    for name in ("data", "output", "work"):
        (tmp_path / name).mkdir()
    return RunState(str(tmp_path / "data"), str(tmp_path / "output"), str(tmp_path / "work"))


def put(state, name, content, binary=False):
    path = f"{state.data_dir}/{name}"
    if binary:
        with open(path, "wb") as handle:
            handle.write(content)
    else:
        with open(path, "w", newline="") as handle:
            handle.write(content)


def test_text_window_numbers_lines_and_ends_with_a_footer(state):
    put(state, "a.txt", "".join(f"line {i}\n" for i in range(1, 501)))
    out = readers.read(state, {"path": "a.txt", "offset": 1, "limit": 200})
    lines = out["text"].split("\n")
    assert lines[0] == "     1\tline 1"
    assert lines[199] == "   200\tline 200"
    assert lines[-1] == '[fileops: showing 1-200 of 500 lines. Next: read_file(path="a.txt", offset=201)]'
    entry = state.ledger.get("a.txt")
    assert entry.read_complete is False
    assert entry.ranges == [[1, 200]]


def test_reading_everything_completes_the_ledger_entry(state):
    put(state, "a.txt", "".join(f"line {i}\n" for i in range(1, 501)))
    out = readers.read(state, {"path": "a.txt", "offset": 1, "limit": 1000})
    assert out["text"].endswith("End of file.]")
    assert state.ledger.get("a.txt").read_complete is True


def test_long_line_is_cut_and_makes_the_read_incomplete(state):
    put(state, "a.txt", "x" * 5000 + "\n")
    out = readers.read(state, {"path": "a.txt"})
    assert "[line cut at 2000 characters]" in out["text"]
    assert state.ledger.get("a.txt").read_complete is False


def test_result_cap_drops_whole_lines(state):
    put(state, "a.txt", "".join("y" * 2000 + "\n" for _ in range(20)))
    out = readers.read(state, {"path": "a.txt", "limit": 20})
    body, footer = out["text"].rsplit("\n", 1)
    assert len(body) <= 20_000
    assert "of 20 lines" in footer and "showing 1-20" not in footer
    assert state.ledger.get("a.txt").read_complete is False


def test_invalid_utf8_is_replaced_and_noted(state):
    put(state, "a.txt", b"ok\nbad \xff byte\n", binary=True)
    out = readers.read(state, {"path": "a.txt"})
    assert "\ufffd" in out["text"]
    assert "invalid UTF-8" in out["text"]


def csv_text(rows):
    return "id,price,name\n" + "".join(f"{i},{i}.5,n\n" for i in range(1, rows + 1))


def test_csv_reports_header_dtypes_and_total_rows(state):
    put(state, "t.csv", csv_text(1200))
    out = readers.read(state, {"path": "t.csv", "limit": 50})
    text = out["text"]
    assert "header: id,price,name" in text
    assert "id (int)" in text and "price (float)" in text and "name (text)" in text
    assert "1200 rows" in text
    assert 'Next: read_file(path="t.csv", offset=51)' in text
    assert state.ledger.get("t.csv").read_complete is False
    readers.read(state, {"path": "t.csv", "limit": 2000})
    assert state.ledger.get("t.csv").read_complete is True


def test_ipynb_and_zip_are_listings_only(state):
    put(state, "n.ipynb", '{"cells": [{"cell_type": "code", "source": ["print(1)\\n", "x"]}]}')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("inner/one.txt", "hello")
    put(state, "z.zip", buffer.getvalue(), binary=True)
    nb = readers.read(state, {"path": "n.ipynb"})
    assert "[cell 1] (code) print(1)" in nb["text"]
    zp = readers.read(state, {"path": "z.zip"})
    assert "inner/one.txt" in zp["text"]
    assert state.ledger.get("n.ipynb").read_complete is False
    assert state.ledger.get("z.zip").read_complete is False


def test_missing_path_says_what_to_do(state):
    out = readers.read(state, {"path": "nope.txt"})
    assert out["ok"] is False
    assert "list_files" in out["text"]


def ooxml(main_part):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(main_part, "<x/>")
    return buffer.getvalue()


SAMPLES = {
    "text": ("a.txt", b"hello\n"),
    "csv": ("a.csv", b"a,b\n1,2\n"),
    "ipynb": ("a.ipynb", b'{"cells": []}'),
    "zip": ("a.zip", None),
    "xlsx": ("a.xlsx", ooxml("xl/workbook.xml")),
    "docx": ("a.docx", ooxml("word/document.xml")),
    "pptx": ("a.pptx", ooxml("ppt/presentation.xml")),
    "pdf": ("a.pdf", b"%PDF-1.4\n%%EOF\n"),
    "png": ("a.png", b"\x89PNG\r\n\x1a\n" + b"\0" * 16),
}


@pytest.mark.parametrize("kind", list(SAMPLES))
def test_every_reader_records_through_run_state(state, monkeypatch, kind):
    name, content = SAMPLES[kind]
    if kind == "zip":
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("one.txt", "1")
        content = buffer.getvalue()
    put(state, name, content, binary=True)
    if kind in ("xlsx", "docx", "pptx", "pdf", "png"):
        monkeypatch.setattr(
            readers, "library_read", lambda *a, **k: render.result(True, "x") | {"_record": (True, None)}
        )
    calls = []
    original = RunState.record_read

    def recorder(self, resolved, **kwargs):
        calls.append(resolved.virtual)
        return original(self, resolved, **kwargs)

    monkeypatch.setattr(RunState, "record_read", recorder)
    out = readers.read(state, {"path": name})
    assert calls == [name]
    assert "_record" not in out


def test_library_kinds_answer_that_the_image_is_needed_and_record_nothing(state):
    name, content = SAMPLES["xlsx"]
    put(state, name, content, binary=True)
    out = readers.read(state, {"path": name})
    assert out["ok"] is False
    assert "sandbox image readers" in out["text"]
    assert state.ledger.get(name) is None
