"""Tests for fileops.paths: the virtual root resolver."""

import importlib.util
import os
from pathlib import Path

import pytest

from app.services.sandbox import kernel as kernel_module
from app.services.sandbox.fileops.paths import VirtualRoot
from app.services.sandbox.fileops.validators import FileOpsError


@pytest.fixture
def roots(tmp_path):
    out = tmp_path / "out"
    data = tmp_path / "data"
    out.mkdir()
    data.mkdir()
    return out, data, VirtualRoot(str(out), str(data))


def test_relative_paths_normalise(roots):
    out, data, root = roots
    (data / "a.md").write_text("x")
    assert root.resolve("./a.md").virtual == "a.md"
    assert root.resolve("a.md").real == str(data.resolve() / "a.md")
    with pytest.raises(FileOpsError) as exc:
        root.resolve("x/../a.md")
    assert exc.value.code == "path_escape"


@pytest.mark.parametrize("bad", ["/etc/passwd", "../x", "a/../../x", "a\0b", "", "/app/output/a.md"])
def test_rejected_table(roots, bad):
    _, _, root = roots
    with pytest.raises(FileOpsError) as exc:
        root.resolve(bad)
    assert exc.value.code == "path_escape"
    assert str(exc.value) == "path must be inside the sandbox"


def test_empty_and_dot_are_the_root_for_entries(roots):
    out, data, root = roots
    (data / "a.md").write_text("x")
    assert [e.virtual for e in root.entries("")] == ["a.md"]
    assert [e.virtual for e in root.entries(".")] == ["a.md"]


def test_symlink_component_is_rejected(roots, tmp_path):
    out, data, root = roots
    (data / "sub").mkdir()
    (data / "sub" / "a.txt").write_text("x")
    os.symlink(data / "sub", data / "link")
    with pytest.raises(FileOpsError):
        root.resolve("link/a.txt")
    outside = tmp_path / "secret.txt"
    outside.write_text("s")
    os.symlink(outside, data / "evil.txt")
    with pytest.raises(FileOpsError):
        root.resolve("evil.txt")


def test_output_shadows_input(roots):
    out, data, root = roots
    (data / "a.md").write_text("in")
    (out / "a.md").write_text("out")
    resolved = root.resolve("a.md")
    assert resolved.source == "output"
    assert resolved.exists and not resolved.is_dir


def test_missing_path_resolves_to_output(roots):
    _, _, root = roots
    resolved = root.resolve("new.md")
    assert resolved.exists is False
    assert resolved.source == "output"


def _kernel_inside():
    spec = importlib.util.spec_from_file_location("kernel_for_paths", kernel_module.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SandboxContext._inside


@pytest.mark.parametrize(
    "name", ["/abs", "../x", "a/../../x", "", "a/../..", "sub/../../x", "/", "..", "a\0b"]
)
def test_resolver_rejects_everything_the_kernel_context_rejects(roots, name):
    out, data, root = roots
    inside = _kernel_inside()
    try:
        inside(str(data), name)
    except (ValueError, OSError):
        with pytest.raises(FileOpsError):
            root.resolve(name)
    else:  # pragma: no cover - the table holds only names the kernel rejects
        pytest.fail(f"kernel accepted {name!r}")


def test_entries_merge_and_sort(roots):
    out, data, root = roots
    (data / "b.txt").write_text("1")
    (data / "Alpha.txt").write_text("1")
    (data / "sub").mkdir()
    (data / "sub" / "deep.txt").write_text("1")
    (out / "b.txt").write_text("22")
    (out / "c.txt").write_text("1")
    flat = root.entries(".")
    assert [e.virtual for e in flat] == ["Alpha.txt", "b.txt", "c.txt", "sub"]
    by_name = {e.virtual: e for e in flat}
    assert by_name["sub"].is_dir
    assert by_name["b.txt"].source == "output" and by_name["b.txt"].size == 2
    deep = root.entries(".", recursive=True)
    assert "sub/deep.txt" in [e.virtual for e in deep]
    assert [e.virtual for e in root.entries("sub")] == ["sub/deep.txt"]


def test_write_target_is_flat(roots):
    _, _, root = roots
    assert root.write_target("./a.md") == "a.md"
    with pytest.raises(FileOpsError) as exc:
        root.write_target("sub/a.md")
    assert exc.value.code == "not_flat"
    with pytest.raises(FileOpsError):
        root.write_target("../a.md")


def test_free_name_skips_both_roots(roots):
    out, data, root = roots
    (data / "a.md").write_text("x")
    (out / "a (2).md").write_text("x")
    assert root.free_name("a.md") == "a (3).md"
    assert root.free_name("fresh.md") == "fresh.md"
