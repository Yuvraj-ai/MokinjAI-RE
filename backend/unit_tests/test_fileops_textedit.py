"""Tests for fileops.textedit: write_file and edit_file operations."""

import os
import zipfile

import pytest

from app.services.sandbox.fileops import readers, textedit
from app.services.sandbox.fileops.state import RunState


@pytest.fixture
def state(tmp_path):
    for name in ("data", "output", "work"):
        (tmp_path / name).mkdir()
    return RunState(
        str(tmp_path / "data"), str(tmp_path / "output"), str(tmp_path / "work"), persist_output=True
    )


def out(state, name):
    return os.path.join(state.output_dir, name)


def read_all(state, path):
    return readers.read(state, {"path": path, "limit": 100000})


def leftovers(state):
    return [n for n in os.listdir(state.output_dir) if n.endswith(".tmp")]


# -- write ------------------------------------------------------------------ #


def test_new_file_is_created_exclusively(state, monkeypatch):
    first = textedit.write(state, {"path": "a.md", "content": "first\n"})
    assert first["ok"] is True
    second = textedit.write(state, {"path": "a.md", "content": "second\n", "overwrite": False})
    assert second["ok"] is False
    assert second["text"].startswith("'a.md' already exists")
    assert open(out(state, "a.md")).read() == "first\n"

    def lose_race(src, dst, *args, **kwargs):
        raise FileExistsError(dst)

    monkeypatch.setattr(os, "link", lose_race)
    raced = textedit.write(state, {"path": "b.md", "content": "x"})
    assert raced["ok"] is False
    assert leftovers(state) == []


def test_overwrite_needs_a_read_then_is_atomic(state, monkeypatch):
    textedit.write(state, {"path": "a.md", "content": "one\n"})
    state.ledger._entries.clear()  # as if written by Python earlier
    guarded = textedit.write(state, {"path": "a.md", "content": "two\n", "overwrite": True})
    assert guarded["ok"] is False
    assert open(out(state, "a.md")).read() == "one\n"

    read_all(state, "a.md")
    done = textedit.write(state, {"path": "a.md", "content": "two\n", "overwrite": True})
    assert done["ok"] is True
    assert open(out(state, "a.md")).read() == "two\n"

    read_all(state, "a.md")

    def boom(src, dst):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(os, "replace", boom)
    failed = textedit.write(state, {"path": "a.md", "content": "three\n", "overwrite": True})
    assert failed["ok"] is False
    assert open(out(state, "a.md")).read() == "two\n"
    assert leftovers(state) == []


def test_write_gives_a_complete_ledger_entry(state):
    textedit.write(state, {"path": "a.md", "content": "one\ntwo\n"})
    entry = state.ledger.get("a.md")
    assert entry is not None and entry.read_complete is True and entry.stale is False
    assert entry.source == "output"


@pytest.mark.parametrize("name", ["a.docx", "a.xlsx", "a.pptx", "a.pdf", "a.png"])
def test_extension_allow_list(state, name):
    result = textedit.write(state, {"path": name, "content": "x"})
    assert result["ok"] is False
    assert "write_file only handles text files" in result["text"]
    assert "file_format_guide" not in result["text"]
    assert not os.path.exists(out(state, name))
    if name == "a.docx":
        assert "execute_python" in result["text"]


@pytest.mark.parametrize("name,content", [("bad.json", '{"a": 1,'), ("bad.py", "def f(:\n    pass\n")])
def test_syntax_gate(state, name, content):
    result = textedit.write(state, {"path": name, "content": content})
    assert result["ok"] is False
    assert "line" in result["text"]
    assert not os.path.exists(out(state, name))


def test_truncation_footer_is_refused(state):
    footer = '[fileops: showing 1-200 of 900 lines. Next: read_file(path="a.md", offset=201)]'
    result = textedit.write(state, {"path": "a.md", "content": f"hello\n{footer}\n"})
    assert result["ok"] is False
    assert not os.path.exists(out(state, "a.md"))


def test_content_cap(state):
    result = textedit.write(state, {"path": "a.txt", "content": "x" * (4 * 2**20 + 1)})
    assert result["ok"] is False
    assert not os.path.exists(out(state, "a.txt"))


def test_flat_target(state):
    result = textedit.write(state, {"path": "sub/a.md", "content": "x"})
    assert result["ok"] is False
    assert "directly in /app/output" in result["text"]


def test_write_over_an_input_name_goes_to_a_versioned_copy(state):
    with open(os.path.join(state.data_dir, "report.md"), "w") as handle:
        handle.write("input\n")
    read_all(state, "report.md")
    result = textedit.write(state, {"path": "report.md", "content": "new\n", "overwrite": True})
    assert result["ok"] is True
    assert open(out(state, "report (2).md")).read() == "new\n"
    assert open(os.path.join(state.data_dir, "report.md")).read() == "input\n"
    assert "report (2).md" in result["text"] and "report.md" in result["text"]


def test_write_on_an_input_name_without_overwrite_is_refused(state):
    with open(os.path.join(state.data_dir, "report.md"), "w") as handle:
        handle.write("input\n")
    result = textedit.write(state, {"path": "report.md", "content": "new\n", "overwrite": False})
    assert result["ok"] is False
    assert result["text"].startswith(
        "'report.md' already exists. To replace it, read it with read_file, then call write_file with overwrite=true"
    )
    assert os.listdir(state.output_dir) == []


# -- edit ------------------------------------------------------------------- #


def make(state, name, data, *, folder="output"):
    path = os.path.join(state.output_dir if folder == "output" else state.data_dir, name)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode())
    return path


def test_unique_match_edit_returns_a_diff(state):
    make(state, "a.txt", "alpha\nold\nomega\n")
    read_all(state, "a.txt")
    result = textedit.edit(state, {"path": "a.txt", "old_string": "old", "new_string": "new"})
    assert result["ok"] is True
    assert "-old" in result["text"].splitlines()
    assert "+new" in result["text"].splitlines()
    assert open(out(state, "a.txt")).read() == "alpha\nnew\nomega\n"


def test_zero_match_shows_closest_numbered_lines(state):
    make(state, "a.txt", "alpha beta\ngamma delta\nepsilon\n")
    read_all(state, "a.txt")
    result = textedit.edit(state, {"path": "a.txt", "old_string": "gamma deltx", "new_string": "x"})
    assert result["ok"] is False
    assert "not found" in result["text"]
    assert "     2\tgamma delta" in result["text"]


def test_multiple_matches_list_line_numbers_and_replace_all_works(state):
    make(state, "a.txt", "x\nfoo\ny\nfoo\n")
    read_all(state, "a.txt")
    many = textedit.edit(state, {"path": "a.txt", "old_string": "foo", "new_string": "bar"})
    assert many["ok"] is False
    assert "2" in many["text"] and "4" in many["text"]
    assert open(out(state, "a.txt")).read() == "x\nfoo\ny\nfoo\n"
    done = textedit.edit(state, {"path": "a.txt", "old_string": "foo", "new_string": "bar", "replace_all": True})
    assert done["ok"] is True
    assert open(out(state, "a.txt")).read() == "x\nbar\ny\nbar\n"


def test_identical_strings_rejected(state):
    make(state, "a.txt", "x\n")
    read_all(state, "a.txt")
    result = textedit.edit(state, {"path": "a.txt", "old_string": "x", "new_string": "x"})
    assert result["ok"] is False
    assert "identical" in result["text"]


def test_crlf_and_bom_are_preserved(state):
    make(state, "b.txt", b"\xef\xbb\xbfa\r\nb\r\n")
    read_all(state, "b.txt")
    result = textedit.edit(state, {"path": "b.txt", "old_string": "a\nb", "new_string": "a\nc"})
    assert result["ok"] is True
    assert open(out(state, "b.txt"), "rb").read() == b"\xef\xbb\xbfa\r\nc\r\n"


def test_mixed_line_endings_refused(state):
    make(state, "m.txt", b"a\r\nb\nc\n")
    read_all(state, "m.txt")
    result = textedit.edit(state, {"path": "m.txt", "old_string": "a", "new_string": "z"})
    assert result["ok"] is False
    assert "mixed line endings" in result["text"]


def test_non_utf8_refused(state):
    make(state, "n.txt", b"caf\xe9\n")
    read_all(state, "n.txt")
    result = textedit.edit(state, {"path": "n.txt", "old_string": "caf", "new_string": "tea"})
    assert result["ok"] is False
    assert "UTF-8" in result["text"]
    assert open(out(state, "n.txt"), "rb").read() == b"caf\xe9\n"


def test_office_and_pdf_refused_with_the_library_hint(state):
    path = out(state, "x.docx")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w/>")
    result = textedit.edit(state, {"path": "x.docx", "old_string": "a", "new_string": "b"})
    assert result["ok"] is False
    assert "python-docx" in result["text"]
    assert "file_format_guide" not in result["text"]


def test_edit_requires_a_read_and_a_fresh_hash(state):
    make(state, "a.txt", "one\ntwo\n")
    first = textedit.edit(state, {"path": "a.txt", "old_string": "one", "new_string": "1"})
    assert first["ok"] is False
    assert first["text"].startswith("edit_file needs a read first: call read_file on 'a.txt'")
    read_all(state, "a.txt")
    make(state, "a.txt", "one\nTWO\n")
    stale = textedit.edit(state, {"path": "a.txt", "old_string": "one", "new_string": "1"})
    assert stale["ok"] is False
    assert "file changed since read" in stale["text"]


def test_edit_within_read_range_succeeds_outside_fails(state):
    make(state, "a.txt", "".join(f"line {i}\n" for i in range(1, 31)))
    readers.read(state, {"path": "a.txt", "offset": 1, "limit": 10})
    inside = textedit.edit(state, {"path": "a.txt", "old_string": "line 3\n", "new_string": "three\n"})
    assert inside["ok"] is True
    outside = textedit.edit(state, {"path": "a.txt", "old_string": "line 25\n", "new_string": "x\n"})
    assert outside["ok"] is False
    assert "only part of 'a.txt'" in outside["text"]


def test_edit_of_an_input_makes_a_copy(state):
    make(state, "notes.txt", "keep\nthis\n", folder="data")
    read_all(state, "notes.txt")
    result = textedit.edit(state, {"path": "notes.txt", "old_string": "this", "new_string": "that"})
    assert result["ok"] is True
    assert (
        "edited a copy: wrote 'notes (2).txt'; 'notes.txt' is unchanged. Use 'notes (2).txt' for further edits."
        in result["text"]
    )
    assert open(os.path.join(state.data_dir, "notes.txt")).read() == "keep\nthis\n"
    assert open(out(state, "notes (2).txt")).read() == "keep\nthat\n"
    assert state.ledger.get("notes (2).txt") is not None
    again = textedit.edit(state, {"path": "notes (2).txt", "old_string": "that", "new_string": "more"})
    assert again["ok"] is True


def test_edit_syntax_gate_on_json(state):
    make(state, "d.json", '{"a": 1}\n')
    read_all(state, "d.json")
    result = textedit.edit(state, {"path": "d.json", "old_string": '"a": 1', "new_string": '"a": '})
    assert result["ok"] is False
    assert open(out(state, "d.json")).read() == '{"a": 1}\n'


def test_edit_never_leaves_a_temp_file(state, monkeypatch):
    make(state, "a.txt", "one\n")
    read_all(state, "a.txt")

    def boom(src, dst):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(os, "replace", boom)
    result = textedit.edit(state, {"path": "a.txt", "old_string": "one", "new_string": "two"})
    assert result["ok"] is False
    assert leftovers(state) == []
    assert open(out(state, "a.txt")).read() == "one\n"


def test_edit_marks_ledger_ranges_when_not_complete(state):
    make(state, "a.txt", "".join(f"line {i}\n" for i in range(1, 31)))
    readers.read(state, {"path": "a.txt", "offset": 1, "limit": 10})
    textedit.edit(state, {"path": "a.txt", "old_string": "line 3\n", "new_string": "three\nextra\n"})
    entry = state.ledger.get("a.txt")
    assert entry.read_complete is False
    assert entry.stale is False
    assert entry.ranges and entry.ranges[0][0] == 1
    # the edited region (lines 3-4 now) is covered, the file still is not complete
    assert any(r[0] <= 3 and 4 <= r[1] for r in entry.ranges)


@pytest.mark.parametrize("kind", ["new", "overwrite", "edit"])
def test_write_enospc_leaves_no_temp_and_no_change(state, monkeypatch, kind):
    make(state, "old.md", "old\n")
    read_all(state, "old.md")
    before = state.ledger.get("old.md")

    def full(fd, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "write", full)
    if kind == "new":
        result = textedit.write(state, {"path": "a.md", "content": "x"})
        name = "a.md"
    elif kind == "overwrite":
        result = textedit.write(state, {"path": "old.md", "content": "x", "overwrite": True})
        name = "old.md"
    else:
        result = textedit.edit(state, {"path": "old.md", "old_string": "old", "new_string": "new"})
        name = "old.md"
    assert result["ok"] is False
    assert result["text"].startswith(f"could not write '{name}': No space left on device")
    assert leftovers(state) == []
    assert not os.path.exists(out(state, "a.md"))
    assert open(out(state, "old.md")).read() == "old\n"
    assert state.ledger.get("old.md") == before

