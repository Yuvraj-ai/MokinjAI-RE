"""Tests for fileops.dispatch: result shape, unknown ops and failure text."""

import pytest

from app.services.sandbox import fileops
from app.services.sandbox.fileops import dispatch as dispatch_module
from app.services.sandbox.fileops import readers
from app.services.sandbox.fileops.state import RunState


@pytest.fixture
def state(tmp_path):
    for name in ("data", "output", "work"):
        (tmp_path / name).mkdir()
    (tmp_path / "data" / "a.txt").write_text("one\ntwo\n")
    return RunState(str(tmp_path / "data"), str(tmp_path / "output"), str(tmp_path / "work"))


@pytest.mark.parametrize(
    "op,args",
    [
        ("read", {"path": "a.txt"}),
        ("list", {"path": "."}),
        ("find", {"pattern": "*.txt"}),
        ("grep", {"pattern": "one", "path": "."}),
        ("inspect", {"path": "a.txt"}),
    ],
)
def test_read_op_returns_the_result_shape(state, op, args):
    out = dispatch_module.dispatch(op, args, state)
    assert set(out) == {"ok", "text", "images", "delta", "delivered", "not_delivered"}
    assert out["ok"] is True


def test_unknown_op_raises_value_error(state):
    with pytest.raises(ValueError, match="unknown fileop 'bogus'"):
        dispatch_module.dispatch("bogus", {}, state)


def test_op_exception_becomes_ok_false_text(state, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(readers.text, "read", boom)
    out = dispatch_module.dispatch("read", {"path": "a.txt"}, state)
    assert out["ok"] is False
    assert out["text"].startswith("could not read")
    assert "boom" in out["text"]
    assert "Traceback" not in out["text"]


def test_escaping_path_is_a_sentence_not_an_exception(state):
    out = dispatch_module.dispatch("read", {"path": "../etc/passwd"}, state)
    assert out["ok"] is False
    assert "inside the sandbox" in out["text"]


def test_package_exports_run_op_not_dispatch():
    assert fileops.run_op is dispatch_module.dispatch
    assert fileops.dispatch is dispatch_module


def test_write_and_edit_are_refused_when_persist_is_off(state):
    state.persist_output = False
    for op, args in (
        ("write", {"path": "a.md", "content": "x"}),
        ("edit", {"path": "a.md", "old_string": "a", "new_string": "b"}),
    ):
        result = dispatch_module.dispatch(op, args, state)
        assert result["ok"] is False
        assert result["text"] == "document output is not enabled for this run"


@pytest.fixture
def persist_state(tmp_path):
    for name in ("data", "output", "work"):
        (tmp_path / name).mkdir()
    return RunState(
        str(tmp_path / "data"), str(tmp_path / "output"), str(tmp_path / "work"), persist_output=True
    )


def test_write_then_edit_without_a_read_succeeds(persist_state):
    wrote = dispatch_module.dispatch("write", {"path": "a.md", "content": "one\ntwo\n"}, persist_state)
    assert wrote["ok"] is True
    edited = dispatch_module.dispatch(
        "edit", {"path": "a.md", "old_string": "two", "new_string": "2"}, persist_state
    )
    assert edited["ok"] is True, edited["text"]


def test_edit_then_edit_succeeds(persist_state):
    dispatch_module.dispatch("write", {"path": "a.md", "content": "one\ntwo\nthree\n"}, persist_state)
    first = dispatch_module.dispatch("edit", {"path": "a.md", "old_string": "one", "new_string": "1"}, persist_state)
    second = dispatch_module.dispatch("edit", {"path": "a.md", "old_string": "two", "new_string": "2"}, persist_state)
    assert first["ok"] is True and second["ok"] is True, second["text"]


def test_read_then_edit_then_edit_succeeds(persist_state):
    with open(persist_state.output_dir + "/a.md", "w") as handle:
        handle.write("one\ntwo\nthree\n")
    dispatch_module.dispatch("read", {"path": "a.md"}, persist_state)
    first = dispatch_module.dispatch("edit", {"path": "a.md", "old_string": "one", "new_string": "1"}, persist_state)
    second = dispatch_module.dispatch("edit", {"path": "a.md", "old_string": "two", "new_string": "2"}, persist_state)
    assert first["ok"] is True and second["ok"] is True, second["text"]


def test_python_rewrite_after_edit_makes_next_edit_stale(persist_state):
    dispatch_module.dispatch("write", {"path": "a.md", "content": "one\ntwo\n"}, persist_state)
    dispatch_module.dispatch("edit", {"path": "a.md", "old_string": "one", "new_string": "1"}, persist_state)
    with open(persist_state.output_dir + "/a.md", "w") as handle:
        handle.write("rewritten by python\n")
    stale = dispatch_module.dispatch("edit", {"path": "a.md", "old_string": "two", "new_string": "2"}, persist_state)
    assert stale["ok"] is False
    assert "file changed since read" in stale["text"]


def test_write_result_carries_delta_delivered_and_status_text(persist_state):
    result = dispatch_module.dispatch("write", {"path": "a.md", "content": "hello\n"}, persist_state)
    assert result["ok"] is True
    assert result["delta"]["added"] == ["a.md"]
    assert result["delivered"][0]["name"] == "a.md"
    assert result["not_delivered"] == []
    assert "Delivered" in result["text"]


def test_failed_write_keeps_a_clean_text_but_the_shape(persist_state):
    result = dispatch_module.dispatch("edit", {"path": "a.md", "old_string": "a", "new_string": "b"}, persist_state)
    assert result["ok"] is False
    assert "Delivered" not in result["text"]
    assert set(result) == {"ok", "text", "images", "delta", "delivered", "not_delivered"}
