"""Tests for the fileops text and CSV readers and the single recording point."""

import io
import os
import sys
import zipfile

import pytest

from app.services.sandbox.fileops import browse, readers, render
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


def test_library_kinds_answer_that_the_image_is_needed_and_record_nothing(state, monkeypatch):
    for library in ("openpyxl", "docx", "pptx"):
        monkeypatch.setitem(sys.modules, library, None)  # the venv may carry them; the kernel venv-less path may not
    name, content = SAMPLES["xlsx"]
    put(state, name, content, binary=True)
    out = readers.read(state, {"path": name})
    assert out["ok"] is False
    assert "sandbox image readers" in out["text"]
    assert state.ledger.get(name) is None


# -- list and find ----------------------------------------------------------- #


def put_output(state, name, content="x"):
    with open(f"{state.output_dir}/{name}", "w") as handle:
        handle.write(content)


def test_list_files_merges_sorts_and_paginates(state):
    for i in range(205):
        put(state, f"f{i:03d}.txt", "x")
    put(state, "b.txt", "data")
    put_output(state, "b.txt", "output-version")
    put(state, "Zeta.txt", "z")
    put(state, "alpha.txt", "a")
    os.mkdir(f"{state.data_dir}/sub")
    out = browse.list_files(state, {"path": ".", "limit": 200})
    lines = out["text"].split("\n")
    assert lines[-1] == '[fileops: showing 1-200 of 209 entries. Next: list_files(path=".", offset=200)]'
    body = lines[:-1]
    assert len(body) == 201  # header + 200 entries
    names = [line.split("\t")[0] for line in body[1:]]
    assert names == sorted(names, key=lambda n: (n.casefold(), n))
    nxt = browse.list_files(state, {"path": ".", "limit": 200, "offset": 200})
    assert nxt["text"].endswith("End of file.]")
    full = browse.list_files(state, {"path": ".", "limit": 500})["text"].split("\n")
    assert full[0] == "name\tsize\ttype\tmtime\tsource"
    row = next(line for line in full if line.startswith("b.txt\t"))
    cells = row.split("\t")
    assert cells[1] == str(len("output-version"))
    assert cells[2] == "text/plain"
    assert cells[3].endswith("Z") and "T" in cells[3]
    assert cells[4] == "output"
    assert any(line.startswith("sub/\t") for line in full)


def test_list_files_recursive_walks_data_subdirectories(state):
    os.makedirs(f"{state.data_dir}/sub/deep")
    put(state, "sub/one.csv", "a\n1\n")
    put(state, "sub/deep/two.md", "# t")
    flat = browse.list_files(state, {"path": "."})["text"]
    assert "sub/one.csv" not in flat
    deep = browse.list_files(state, {"path": ".", "recursive": True})["text"]
    assert "sub/one.csv\t" in deep and "sub/deep/two.md\t" in deep


def test_list_files_does_not_open_a_fifo(state):
    import signal

    os.mkfifo(f"{state.output_dir}/pipe")
    put_output(state, "ok.txt", "fine")

    def _hang(*_):
        raise AssertionError("list_files blocked on a FIFO")

    old = signal.signal(signal.SIGALRM, _hang)
    signal.alarm(3)
    try:
        out = browse.list_files(state, {"path": "."})
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    rows = {line.split("\t")[0]: line.split("\t") for line in out["text"].split("\n") if "\t" in line}
    assert rows["pipe"][2] == "special"
    assert rows["ok.txt"][2] == "text/plain"


def test_list_files_on_a_missing_path_says_what_to_do(state):
    out = browse.list_files(state, {"path": "nope"})
    assert out["ok"] is False
    assert "not found" in out["text"]


def test_find_files_double_star(state):
    os.makedirs(f"{state.data_dir}/sub/deep")
    put(state, "top.csv", "a")
    put(state, "sub/mid.csv", "a")
    put(state, "sub/deep/low.csv", "a")
    put(state, "sub/note.txt", "a")
    put(state, "x1.csv", "a")
    out = browse.find(state, {"pattern": "**/*.csv"})["text"]
    for name in ("top.csv", "sub/mid.csv", "sub/deep/low.csv"):
        assert name in out
    assert "note.txt" not in out
    shallow = browse.find(state, {"pattern": "*.csv"})["text"]
    assert "top.csv" in shallow and "sub/mid.csv" not in shallow
    one = browse.find(state, {"pattern": "x?.csv"})["text"]
    assert "x1.csv" in one and "top.csv" not in one
    limited = browse.find(state, {"pattern": "**/*.csv", "limit": 2})["text"].split("\n")
    assert len(limited) == 3
    assert limited[-1].startswith("[fileops: showing 1-2 of 4 matches. Next: find_files(")


def test_find_files_with_no_match_says_so(state):
    out = browse.find(state, {"pattern": "*.zzz"})
    assert out["ok"] is True
    assert "no files match" in out["text"].lower()


@pytest.mark.parametrize(
    "pattern,path,expected",
    [
        ("*.csv", "a.csv", True),
        ("*.csv", "d/a.csv", False),
        ("**/*.csv", "a.csv", True),
        ("**/*.csv", "d/e/a.csv", True),
        ("d/**", "d/e/f.txt", True),
        ("?.txt", "a.txt", True),
        ("?.txt", "ab.txt", False),
        ("a.b", "axb", False),
        ("[x].txt", "[x].txt", True),
        ("d/*/z", "d/y/z", True),
        ("d/*/z", "d/y/w/z", False),
    ],
)
def test_glob_to_regex_table(pattern, path, expected):
    assert bool(browse.glob_to_regex(pattern).fullmatch(path)) is expected


def test_list_and_find_leave_no_ledger_entry(state):
    put(state, "a.txt", "x")
    browse.list_files(state, {"path": "."})
    browse.find(state, {"pattern": "*"})
    assert state.ledger.get("a.txt") is None


# -- grep ------------------------------------------------------------------ #


def _grep_tree(state):
    put(state, "a.md", "alpha\nbeta a.b\ngamma\ndelta\nalpha again\n")
    put(state, "b.txt", "alpha in text\nnothing\n")
    put(state, "bin.dat", b"alpha\x00binary", binary=True)
    put(state, "bad.txt", b"alpha \xff\xfe broken", binary=True)


def test_grep_modes(state):
    _grep_tree(state)
    files = browse.grep(state, {"pattern": "alpha", "path": "."})["text"]
    body = files.split("[fileops:")[0]
    assert "a.md" in body and "b.txt" in body
    assert "bin.dat" not in body and "bad.txt" not in body
    assert "2 binary or non-UTF-8 files skipped" in files
    content = browse.grep(state, {"pattern": "gamma", "path": ".", "output": "content", "context": 1})["text"]
    assert "a.md-2-beta a.b" in content
    assert "a.md:3:gamma" in content
    assert "a.md-4-delta" in content
    count = browse.grep(state, {"pattern": "alpha", "path": ".", "output": "count"})["text"]
    assert "a.md:2" in count and "b.txt:1" in count
    literal = browse.grep(state, {"pattern": "a.b", "path": ".", "literal": True})["text"]
    assert "a.md" in literal
    exact = browse.grep(state, {"pattern": "axb", "path": ".", "literal": True})["text"]
    assert "a.md" not in exact.split("[fileops:")[0]
    only_md = browse.grep(state, {"pattern": "alpha", "path": ".", "glob": "*.md"})["text"]
    assert "a.md" in only_md and "b.txt" not in only_md
    limited = browse.grep(state, {"pattern": "alpha", "path": ".", "output": "content", "limit": 1})["text"]
    assert limited.count(":alpha") == 1
    assert "of 3 matches" in limited


def test_grep_a_single_file_path(state):
    _grep_tree(state)
    out = browse.grep(state, {"pattern": "alpha", "path": "b.txt", "output": "content"})["text"]
    assert "b.txt:1:alpha in text" in out and "a.md" not in out


def test_grep_invalid_regex_returns_the_diagnostic(state):
    _grep_tree(state)
    out = browse.grep(state, {"pattern": "(", "path": "."})
    assert out["ok"] is False
    assert "invalid regular expression" in out["text"]
    assert "unterminated subpattern" in out["text"]


def test_grep_leaves_no_ledger_entry(state):
    _grep_tree(state)
    browse.grep(state, {"pattern": "alpha", "path": ".", "output": "content"})
    assert state.ledger.get("a.md") is None


# -- inspect --------------------------------------------------------------- #


def _fields(text):
    return dict(line.split(": ", 1) for line in text.split("\n") if ": " in line and not line.startswith("["))


def _zip_bytes(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_inspect_reports_flags_without_a_ledger_entry(state):
    put(state, "a.txt", "one\ntwo\nthree\n")
    put(state, "bom.txt", b"\xef\xbb\xbfhello\n", binary=True)
    put(state, "latin.txt", b"caf\xe9\n", binary=True)
    macro = _zip_bytes({"[Content_Types].xml": "<x/>", "xl/workbook.xml": "<w/>", "xl/vbaProject.bin": "vba"})
    put(state, "m.xlsx", macro, binary=True)
    blob = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "EncryptionInfo".encode("utf-16-le") + b"\x00" * 600
    put(state, "enc.doc", blob, binary=True)
    put(state, "bomb.zip", _zip_bytes({"zeros.bin": b"\x00" * 5_000_000}), binary=True)

    fields = _fields(browse.inspect(state, {"path": "a.txt"})["text"])
    assert fields["path"] == "a.txt" and fields["source"] == "input" and fields["size"] == "14"
    assert fields["encoding"] == "utf-8" and fields["lines"] == "3"
    assert _fields(browse.inspect(state, {"path": "bom.txt"})["text"])["encoding"] == "utf-8 with BOM"
    assert _fields(browse.inspect(state, {"path": "latin.txt"})["text"])["encoding"] == "not utf-8"
    assert _fields(browse.inspect(state, {"path": "m.xlsx"})["text"])["macros"] == "yes"
    assert _fields(browse.inspect(state, {"path": "enc.doc"})["text"])["encrypted"] == "yes"
    ratio = _fields(browse.inspect(state, {"path": "bomb.zip"})["text"])["zip_ratio"]
    assert float(ratio) > 100
    assert state.ledger.get("a.txt") is None and state.ledger.get("m.xlsx") is None


def test_inspect_missing_path_says_what_to_do(state):
    out = browse.inspect(state, {"path": "nope.txt"})
    assert out["ok"] is False and "list_files" in out["text"]


def test_inspect_survives_unreadable_content_types(state):
    raw = bytearray(_zip_bytes({"[Content_Types].xml": "<x/>" * 50, "xl/workbook.xml": "<w/>"}))
    # corrupt the deflated body of [Content_Types].xml so reading it fails
    start = raw.index(b"[Content_Types].xml") + len("[Content_Types].xml")
    for i in range(start, start + 6):
        raw[i] ^= 0xFF
    put(state, "broken.xlsx", bytes(raw), binary=True)
    out = browse.inspect(state, {"path": "broken.xlsx"})
    assert out["ok"] is True
    fields = _fields(out["text"])
    assert fields["macros"] == "unknown" and fields["encrypted"] == "unknown"


def test_inspect_without_libraries_omits_library_fields(state, monkeypatch):
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    put(state, "s.xlsx", _zip_bytes({"[Content_Types].xml": "<x/>", "xl/workbook.xml": "<w/>"}), binary=True)
    out = browse.inspect(state, {"path": "s.xlsx"})
    assert out["ok"] is True
    assert "sheets:" not in out["text"]
    assert _fields(out["text"])["macros"] == "no"


def test_grep_content_counts_hits_not_context_rows(state):
    put(state, "a.md", "k: v\nhit one\nk: w\nfiller\nhit two\nk: x\n")
    out = browse.grep(state, {"pattern": "hit", "path": ".", "output": "content", "context": 1, "limit": 1})["text"]
    assert "a.md-1-k: v" in out and "a.md:2:hit one" in out
    assert "hit two" not in out
    assert "showing 1-1 of 2 matches" in out
    assert "limit=2" in out


def test_grep_content_limit_spans_files_with_context(state):
    put(state, "a.md", "hit\nx\nhit\n")
    put(state, "b.md", "hit\n")
    out = browse.grep(state, {"pattern": "hit", "path": ".", "output": "content", "context": 1, "limit": 2})["text"]
    assert out.count(":hit") == 2 and "b.md" not in out
    assert "of 3 matches" in out


def test_inspect_binary_file_reports_binary_encoding(state):
    put(state, "x.bin", b"\x00\x01\x02\x03" * 10, binary=True)
    assert _fields(browse.inspect(state, {"path": "x.bin"})["text"])["encoding"] == "binary"


def test_read_of_a_zip_bomb_docx_is_refused_before_opening(state, monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_BZIP2) as archive:
        archive.writestr("word/document.xml", b"\x00" * 20_000_000)
    put(state, "bomb.docx", buffer.getvalue(), binary=True)
    calls = []
    monkeypatch.setattr(readers.office, "read_docx", lambda *a, **k: calls.append(a) or render.result(True, "x"))
    out = readers.read(state, {"path": "bomb.docx"})
    assert out["ok"] is False
    assert out["text"] == "'bomb.docx' failed the archive safety check (zip_limits); it was not opened"
    assert calls == []
    assert state.ledger.get("bomb.docx") is None


def test_inspect_of_a_zip_bomb_xlsx_never_opens_it_with_openpyxl(state, monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_BZIP2) as archive:
        archive.writestr("[Content_Types].xml", b"<Types/>")
        archive.writestr("xl/workbook.xml", b"<workbook/>")
        archive.writestr("xl/worksheets/sheet1.xml", b"\x00" * 20_000_000)
    put(state, "bomb.xlsx", buffer.getvalue(), binary=True)
    calls = []
    monkeypatch.setattr(readers.office, "sheet_summaries", lambda real: calls.append(real) or ["x"])
    out = browse.inspect(state, {"path": "bomb.xlsx"})
    assert out["ok"] is True
    assert "sheets:" not in out["text"]
    assert calls == []


def test_fit_budget_counts_base64_length():
    from app.services.sandbox.fileops.readers import images

    assert images.fit_budget(["a" * 5, "b" * 5, "c" * 5], limit=12) == (["a" * 5, "b" * 5], 1)
    assert images.fit_budget(["a" * 20], limit=12) == ([], 1)
