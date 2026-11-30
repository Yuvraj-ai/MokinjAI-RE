"""Tests for fileops.manifest: take_manifest and diff."""

import os

import pytest

from app.services.sandbox.fileops import manifest
from app.services.sandbox.fileops.manifest import FileInfo, take_manifest


@pytest.fixture
def out(tmp_path):
    return tmp_path


def put(path, data=b"x", mtime_ns=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime_ns is not None:
        os.utime(path, ns=(mtime_ns, mtime_ns))
    return path


def test_diff_added_changed_removed(out):
    put(out / "keep.txt", b"same")
    put(out / "edit.txt", b"one")
    put(out / "gone.txt", b"bye")
    before = take_manifest(str(out), {})
    put(out / "edit.txt", b"two!")
    (out / "gone.txt").unlink()
    put(out / "new.txt", b"hi")
    put(out / "sub" / "deep.txt", b"d")
    after = take_manifest(str(out), before)
    delta = manifest.diff(before, after)
    assert delta.added == ["new.txt", "sub/deep.txt"]
    assert delta.changed == ["edit.txt"]
    assert delta.removed == ["gone.txt"]


def test_same_content_rewrite_is_not_changed(out):
    put(out / "a.txt", b"same", mtime_ns=1_000_000_000)
    before = take_manifest(str(out), {})
    put(out / "a.txt", b"same", mtime_ns=2_000_000_000)
    after = take_manifest(str(out), before)
    assert manifest.diff(before, after).changed == []


def test_unchanged_files_are_not_rehashed(out, monkeypatch):
    put(out / "a.txt", b"abc")
    put(out / "b.txt", b"def")
    before = take_manifest(str(out), {})
    calls = []
    real = manifest._sha256

    def counting(path, cap):
        calls.append(path)
        return real(path, cap)

    monkeypatch.setattr(manifest, "_sha256", counting)
    take_manifest(str(out), before)
    assert calls == []
    put(out / "b.txt", b"changed!")
    take_manifest(str(out), before)
    assert [os.path.basename(p) for p in calls] == ["b.txt"]


def test_symlink_and_fifo_are_special(out, tmp_path_factory):
    target = tmp_path_factory.mktemp("elsewhere") / "secret.txt"
    target.write_text("do not read")
    os.symlink(target, out / "link.txt")
    os.symlink(target.parent, out / "dirlink")
    os.mkfifo(out / "pipe")
    put(out / "plain.txt", b"ok")
    found = take_manifest(str(out), {})
    assert found["link.txt"].special is True and found["link.txt"].sha256 is None
    assert found["dirlink"].special is True
    assert found["pipe"].special is True
    assert found["plain.txt"].special is False and found["plain.txt"].sha256 is not None
    assert "secret.txt" not in found and not any(k.startswith("dirlink/") for k in found)


def test_hash_above_cap_is_none_and_mtime_decides(out):
    put(out / "big.bin", b"a" * 100, mtime_ns=1_000_000_000)
    before = take_manifest(str(out), {}, hash_cap=10)
    assert before["big.bin"].sha256 is None
    put(out / "big.bin", b"b" * 100, mtime_ns=1_000_000_000)
    assert manifest.diff(before, take_manifest(str(out), before, hash_cap=10)).changed == []
    put(out / "big.bin", b"b" * 100, mtime_ns=3_000_000_000)
    assert manifest.diff(before, take_manifest(str(out), before, hash_cap=10)).changed == ["big.bin"]


def test_size_difference_is_a_change_even_without_hashes():
    before = {"a": FileInfo(1, 5, None)}
    after = {"a": FileInfo(2, 5, None)}
    assert manifest.diff(before, after).changed == ["a"]
