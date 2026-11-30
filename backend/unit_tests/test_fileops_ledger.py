"""Tests for fileops.ledger: read, stale and overwrite guards."""

import pytest

from app.services.sandbox.fileops import ledger as ledger_module
from app.services.sandbox.fileops.ledger import Ledger
from app.services.sandbox.fileops.manifest import Delta
from app.services.sandbox.fileops.paths import Resolved
from app.services.sandbox.fileops.validators import FileOpsError


def resolved(tmp_path, name="a.md", source="output", content="one\ntwo\nthree\n"):
    path = tmp_path / name
    if content is not None:
        path.write_text(content)
    return Resolved(name, str(path), source, path.exists(), False)


def test_read_then_edit_is_allowed(tmp_path):
    ledger = Ledger()
    r = resolved(tmp_path)
    ledger.record_read(r, complete=True)
    assert ledger.check_edit(r, spans=[(1, 2)]) is None


def test_edit_without_read_names_read_file(tmp_path):
    r = resolved(tmp_path)
    with pytest.raises(FileOpsError) as exc:
        Ledger().check_edit(r, spans=[(1, 1)])
    assert exc.value.code == "not_read"
    assert str(exc.value).startswith("edit_file needs a read first: call read_file on 'a.md'")


def test_partial_read_does_not_satisfy_an_edit_outside_its_range(tmp_path):
    ledger = Ledger()
    r = resolved(tmp_path, content="x\n" * 30)
    ledger.record_read(r, complete=False, line_range=(1, 10))
    with pytest.raises(FileOpsError) as exc:
        ledger.check_edit(r, spans=[(20, 22)])
    assert exc.value.code == "partial_read"
    assert str(exc.value).startswith("you have read only part of 'a.md'")
    assert ledger.check_edit(r, spans=[(3, 4)]) is None
    with pytest.raises(FileOpsError):
        ledger.check_edit(r, spans=[(3, 4)], whole_file=True)


def test_ranges_merge_to_complete(tmp_path):
    ledger = Ledger()
    r = resolved(tmp_path, content="\n".join(str(i) for i in range(9)) + "\n")
    ledger.record_read(r, complete=False, line_range=(1, 5))
    entry = ledger.record_read(r, complete=False, line_range=(6, 9))
    assert entry.ranges == [[1, 9]]
    assert entry.read_complete is True
    ledger.check_edit(r, spans=[(1, 9)], whole_file=True)


def test_hash_mismatch_is_stale(tmp_path):
    ledger = Ledger()
    r = resolved(tmp_path)
    ledger.record_read(r, complete=True)
    (tmp_path / "a.md").write_text("changed\n")
    with pytest.raises(FileOpsError) as exc:
        ledger.check_edit(r, spans=[(1, 1)])
    assert exc.value.code == "stale"
    assert "file changed since read; read it again with read_file, then retry" in str(exc.value)


def test_delta_changed_marks_stale_removed_drops_added_shadows(tmp_path):
    ledger = Ledger()
    changed = resolved(tmp_path, "c.md")
    removed = resolved(tmp_path, "r.md")
    shadowed = resolved(tmp_path, "s.md", source="input")
    for r in (changed, removed, shadowed):
        ledger.record_read(r, complete=True)
    ledger.apply_delta(Delta(added=["s.md", "new.md"], changed=["c.md"], removed=["r.md"]))
    assert ledger.get("c.md").stale is True
    assert ledger.get("r.md") is None
    assert ledger.get("s.md").stale is True
    assert ledger.get("new.md") is None
    with pytest.raises(FileOpsError) as exc:
        ledger.check_edit(changed, spans=[(1, 1)])
    assert exc.value.code == "stale"


def test_over_cap_entry_cannot_satisfy_a_write(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger_module, "LEDGER_HASH_MAX_BYTES", 4)
    ledger = Ledger()
    r = resolved(tmp_path, content="0123456789")
    entry = ledger.record_read(r, complete=True)
    assert entry.sha256 is None
    assert entry.size == 10
    with pytest.raises(FileOpsError) as exc:
        ledger.check_overwrite(r)
    assert exc.value.code == "too_large"
    assert "use execute_python" in str(exc.value)
    with pytest.raises(FileOpsError) as exc:
        ledger.check_edit(r, spans=[(1, 1)])
    assert exc.value.code == "too_large"


def test_overwrite_needs_a_complete_fresh_entry(tmp_path):
    ledger = Ledger()
    r = resolved(tmp_path)
    with pytest.raises(FileOpsError) as exc:
        ledger.check_overwrite(r)
    assert exc.value.code == "exists"
    assert str(exc.value).startswith(
        "'a.md' already exists. To replace it, read it with read_file, then call write_file with overwrite=true"
    )
    ledger.record_read(r, complete=False, line_range=(1, 1))
    with pytest.raises(FileOpsError) as exc:
        ledger.check_overwrite(r)
    assert exc.value.code == "partial_read"
    ledger.record_read(r, complete=True)
    assert ledger.check_overwrite(r) is None
    (tmp_path / "a.md").write_text("other\n")
    with pytest.raises(FileOpsError) as exc:
        ledger.check_overwrite(r)
    assert exc.value.code == "stale"


def test_record_write_gives_a_fresh_complete_entry(tmp_path):
    ledger = Ledger()
    r = resolved(tmp_path)
    entry = ledger.record_write(r, read_complete=True, ranges=[[1, 3]])
    assert entry.read_complete is True and entry.stale is False
    assert entry.sha256 is not None
    ledger.check_edit(r, spans=[(1, 3)], whole_file=True)
    ledger.check_overwrite(r)


def test_write_then_edit_of_a_partially_read_file_keeps_ranges(tmp_path):
    ledger = Ledger()
    r = resolved(tmp_path)
    ledger.record_write(r, read_complete=False, ranges=[[2, 3]])
    ledger.check_edit(r, spans=[(2, 3)])
    with pytest.raises(FileOpsError):
        ledger.check_edit(r, spans=[(1, 1)])


def test_two_ledgers_are_independent(tmp_path):
    first, second = Ledger(), Ledger()
    r = resolved(tmp_path)
    first.record_read(r, complete=True)
    assert second.get("a.md") is None
    with pytest.raises(FileOpsError):
        second.check_edit(r, spans=[(1, 1)])


def test_entry_for_input_source_is_kept_separately_from_output(tmp_path):
    ledger = Ledger()
    r = resolved(tmp_path, source="input")
    assert ledger.record_read(r, complete=True).source == "input"
