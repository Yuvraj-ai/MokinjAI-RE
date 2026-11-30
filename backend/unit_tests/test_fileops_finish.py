"""Tests for fileops.finish: validation, caps and quarantine after a call."""

import hashlib
import os
import time

import pytest

from app.services.sandbox.fileops import finish as finish_module
from app.services.sandbox.fileops import validate
from app.services.sandbox.fileops.finish import finish_call
from app.services.sandbox.fileops.paths import Resolved
from app.services.sandbox.fileops.state import RunState


def make_state(tmp_path, **kwargs):
    tmp_path.mkdir(parents=True, exist_ok=True)
    for name in ("data", "output", "work"):
        (tmp_path / name).mkdir(exist_ok=True)
    return RunState(
        str(tmp_path / "data"),
        str(tmp_path / "output"),
        str(tmp_path / "work"),
        persist_output=True,
        **kwargs,
    )


@pytest.fixture
def state(tmp_path):
    return make_state(tmp_path)


def put(state, name, data=b"hello\n", mtime=None):
    path = os.path.join(state.output_dir, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode())
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def rejected(state):
    folder = state.rejected_dir
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def run(state, writes, **kwargs):
    before = state.begin_call()
    writes()
    return finish_call(state, before, **kwargs)


def test_finish_call_reports_delivered_and_not_delivered(state):
    out = run(state, lambda: (put(state, "a.md", "# hi\n"), put(state, "b.json", "{bad")))
    digest = hashlib.sha256(b"# hi\n").hexdigest()
    assert out.delivered == [{"name": "a.md", "size": 5, "sha256": digest, "mime_type": "text/markdown"}]
    assert out.not_delivered == [{"name": "b.json", "reason": "invalid_format"}]
    assert rejected(state) == ["b.json"]
    assert not os.path.exists(os.path.join(state.output_dir, "b.json"))
    assert out.delta.added == ["a.md", "b.json"]
    assert set(out.as_dict()) == {"delta", "delivered", "not_delivered"}


def test_rewritten_file_moves_to_delivered(state):
    run(state, lambda: put(state, "b.json", "{bad"))
    out = run(state, lambda: put(state, "b.json", "{}"))
    assert [d["name"] for d in out.delivered] == ["b.json"]
    assert out.not_delivered == []


def test_delivered_lists_every_valid_file_not_only_this_calls(state):
    run(state, lambda: put(state, "a.md"))
    out = run(state, lambda: put(state, "b.md"))
    assert [d["name"] for d in out.delivered] == ["a.md", "b.md"]


def test_removed_file_leaves_delivered(state):
    run(state, lambda: put(state, "a.md"))
    out = run(state, lambda: os.unlink(os.path.join(state.output_dir, "a.md")))
    assert out.delivered == [] and out.delta.removed == ["a.md"]


def test_cap_by_count_quarantines_newest_first(tmp_path):
    state = make_state(tmp_path, max_files=3)
    out = run(state, lambda: [put(state, f"f{i}.txt", f"{i}\n", mtime=1_000_000 + i) for i in range(1, 6)])
    assert [d["name"] for d in out.delivered] == ["f1.txt", "f2.txt", "f3.txt"]
    assert out.not_delivered == [
        {"name": "f4.txt", "reason": "output_cap_files"},
        {"name": "f5.txt", "reason": "output_cap_files"},
    ]
    assert rejected(state) == ["f4.txt", "f5.txt"]


def _accept_everything(monkeypatch):
    monkeypatch.setattr(validate, "validate_output", lambda real, name: None)


def test_cap_boundary_exactly_at_the_limit_delivers_everything(tmp_path, monkeypatch):
    _accept_everything(monkeypatch)
    state = make_state(tmp_path)
    out = run(state, lambda: [put(state, f"z{i:02}.txt", b"") for i in range(50)])
    assert len(out.delivered) == 50 and out.not_delivered == []
    over = run(state, lambda: put(state, "z99.txt", b""))
    assert [n["reason"] for n in over.not_delivered] == ["output_cap_files"]
    assert len(over.delivered) == 50

    state2 = make_state(tmp_path / "two")
    half = 104_857_600

    def sparse():
        for name in ("a.txt", "b.txt"):
            with open(os.path.join(state2.output_dir, name), "wb") as handle:
                handle.truncate(half)

    exact = run(state2, sparse)
    assert exact.not_delivered == [] and len(exact.delivered) == 2
    extra = run(state2, lambda: put(state2, "c.txt", b"x"))
    assert extra.not_delivered == [{"name": "c.txt", "reason": "output_cap_bytes"}]


def test_cap_by_bytes_after_count(tmp_path):
    state = make_state(tmp_path, max_bytes=100)
    out = run(
        state,
        lambda: [put(state, "a.txt", "a" * 60, mtime=1_000_001), put(state, "b.txt", "b" * 60, mtime=1_000_002)],
    )
    assert [d["name"] for d in out.delivered] == ["a.txt"]
    assert out.not_delivered == [{"name": "b.txt", "reason": "output_cap_bytes"}]


def test_cap_does_not_touch_files_from_earlier_calls(tmp_path):
    state = make_state(tmp_path, max_files=3)
    run(state, lambda: [put(state, f"f{i}.txt", "x", mtime=1_000_000 + i) for i in range(1, 4)])
    out = run(state, lambda: put(state, "f0.txt", "x", mtime=1))
    assert [n["name"] for n in out.not_delivered] == ["f0.txt"]
    assert [d["name"] for d in out.delivered] == ["f1.txt", "f2.txt", "f3.txt"]


def test_quarantine_collision_and_flattening(state):
    run(state, lambda: put(state, "sub/a.txt", "x"))
    run(state, lambda: put(state, "sub/a.txt", "y"))
    assert rejected(state) == ["sub__a (2).txt", "sub__a.txt"]


def test_emptied_subdirectories_are_removed(state):
    run(state, lambda: put(state, "sub/deep/a.txt", "x"))
    assert os.listdir(state.output_dir) == []


def test_quarantine_without_space_still_removes_the_file(state, monkeypatch):
    def full(src, dst, *args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(finish_module.shutil, "copy2", full)
    out = run(state, lambda: put(state, "b.json", "{bad"))
    assert not os.path.exists(os.path.join(state.output_dir, "b.json"))
    assert "no copy was kept" in "\n".join(out.lines)
    assert out.not_delivered == [{"name": "b.json", "reason": "invalid_format"}]


def test_symlink_is_removed_never_followed(state, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    out = run(state, lambda: os.symlink(secret, os.path.join(state.output_dir, "link.txt")))
    assert out.not_delivered == [{"name": "link.txt", "reason": "invalid_format"}]
    assert not os.path.lexists(os.path.join(state.output_dir, "link.txt"))
    assert secret.read_text() == "secret"
    assert rejected(state) == []


def test_validation_budget_marks_slow_files_invalid(state, monkeypatch):
    def slow(real, name):
        time.sleep(1)

    monkeypatch.setattr(validate, "validate_output", slow)
    started = time.monotonic()
    out = run(state, lambda: put(state, "a.md"), budget_s=0.2)
    assert time.monotonic() - started < 0.9
    assert out.not_delivered == [{"name": "a.md", "reason": "invalid_format"}]


def test_ledger_is_updated_by_the_delta(state):
    for name in ("keep.md", "edit.md", "gone.md"):
        put(state, name)
        state.ledger.record_read(Resolved(name, os.path.join(state.output_dir, name), "output", True, False), complete=True)
    run(
        state,
        lambda: (put(state, "edit.md", "changed\n"), os.unlink(os.path.join(state.output_dir, "gone.md"))),
    )
    assert state.ledger.get("edit.md").stale is True
    assert state.ledger.get("gone.md") is None
    assert state.ledger.get("keep.md").stale is False


def test_leftover_temp_file_is_bad_name(state):
    out = run(state, lambda: put(state, ".a.md.123.tmp", "half"))
    assert out.not_delivered == [{"name": ".a.md.123.tmp", "reason": "bad_name"}]


def test_own_path_is_not_marked_stale(state):
    for name in ("a.md", "other.md"):
        put(state, name)
    for name in ("a.md", "other.md"):
        state.ledger.record_read(Resolved(name, os.path.join(state.output_dir, name), "output", True, False), complete=True)

    def write():
        put(state, "a.md", "new\n")
        state.ledger.record_write(Resolved("a.md", os.path.join(state.output_dir, "a.md"), "output", True, False), read_complete=True, ranges=[])
        put(state, "other.md", "new\n")

    run(state, write, own="a.md")
    assert state.ledger.get("a.md").stale is False
    assert state.ledger.get("other.md").stale is True


def test_own_path_dropped_from_ledger_when_not_delivered(state):
    def write():
        put(state, "x.json", "{bad")
        state.ledger.record_write(Resolved("x.json", os.path.join(state.output_dir, "x.json"), "output", True, False), read_complete=True, ranges=[])

    out = run(state, write, own="x.json")
    assert out.not_delivered[0]["name"] == "x.json"
    assert state.ledger.get("x.json") is None


def test_one_bad_file_does_not_abort_the_report(state, monkeypatch):
    real = validate.validate_output

    def flaky(path, name):
        if name == "bad.md":
            raise RuntimeError("boom")
        return real(path, name)

    monkeypatch.setattr(validate, "validate_output", flaky)
    out = run(state, lambda: (put(state, "bad.md"), put(state, "good.md")))
    assert [d["name"] for d in out.delivered] == ["good.md"]
    assert out.not_delivered == [{"name": "bad.md", "reason": "invalid_format"}]


def test_status_lines_use_render_status(state):
    out = run(state, lambda: (put(state, "a.md"), put(state, "b.json", "{bad")))
    text = "\n".join(out.lines)
    assert "Delivered:" in text and "- a.md" in text
    assert "Not delivered:" in text and "- b.json: invalid_format." in text


def test_delivered_mime_maps_a_zip_instead_of_reading_it(tmp_path, monkeypatch):
    """The MIME sniff of a large DOCX must not copy the archive into memory (Task 17 measure)."""
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w/>")
    path = tmp_path / "a.docx"
    path.write_bytes(buffer.getvalue())

    def whole_read(_path):
        raise AssertionError("the whole file was read")

    monkeypatch.setattr(finish_module, "_sniff", whole_read, raising=False)
    monkeypatch.setattr("app.services.sandbox.fileops.readers._sniff", whole_read)
    assert finish_module._mime(str(path), "a.docx") == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    text = tmp_path / "a.md"
    text.write_text("# hi")
    assert finish_module._mime(str(text), "a.md") == "text/markdown"
