"""Host-side output caps, layer 2: pure logic, no Docker."""

import io
import tarfile
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.sandbox import output_caps
from app.services.sandbox.output_caps import (
    OutputCaps,
    OutputCapper,
    UnsafeOutputPath,
    cap_entries,
    check_member_name,
    read_tar_capped,
)


def build_tar(members) -> io.BytesIO:
    """`members`: (name, type, content or linkname) tuples."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, kind, payload in members:
            info = tarfile.TarInfo(name)
            info.type = kind
            if kind == tarfile.REGTYPE:
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            else:
                if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                    info.linkname = payload
                archive.addfile(info)
    buffer.seek(0)
    return buffer


def open_tar(buffer, mode="r:*"):
    return tarfile.open(fileobj=buffer, mode=mode)


def test_capper_admits_exactly_the_limits():
    capper = OutputCapper(OutputCaps(3, 10), source="t")
    assert [capper.admit("a", 5), capper.admit("b", 5), capper.admit("c", 0)] == [True] * 3
    assert capper.admit("d", 0) is False

    capper = OutputCapper(OutputCaps(5, 10), source="t")
    assert capper.admit("a", 6) and capper.admit("b", 4)
    assert capper.admit("c", 1) is False


def test_capper_skips_a_big_file_and_admits_a_later_small_one():
    capper = OutputCapper(OutputCaps(5, 10), source="t")
    assert capper.admit("big", 11) is False
    assert capper.admit("small", 3) is True


def test_zero_byte_files_count_toward_the_file_cap():
    capper = OutputCapper(OutputCaps(2, 100), source="t")
    assert capper.admit("a", 0) and capper.admit("b", 0)
    assert capper.admit("c", 0) is False


def test_read_tar_capped_returns_only_regular_files():
    tar = build_tar(
        [
            ("keep.txt", tarfile.REGTYPE, b"data"),
            ("link", tarfile.SYMTYPE, "/etc/passwd"),
            ("hard", tarfile.LNKTYPE, "keep.txt"),
            ("dev", tarfile.CHRTYPE, None),
            ("pipe", tarfile.FIFOTYPE, None),
            ("dir", tarfile.DIRTYPE, None),
        ]
    )
    with open_tar(tar) as archive:
        assert read_tar_capped(archive, OutputCaps(50, 10**6), source="t") == [
            ("keep.txt", b"data")
        ]


def test_read_tar_capped_keeps_nested_and_non_ascii_names():
    tar = build_tar(
        [
            ("./a.txt", tarfile.REGTYPE, b"1"),
            ("sub/dír/файл 1.txt", tarfile.REGTYPE, b"2"),
        ]
    )
    with open_tar(tar) as archive:
        names = [name for name, _ in read_tar_capped(archive, OutputCaps(50, 10**6), source="t")]
    assert names == ["a.txt", "sub/dír/файл 1.txt"]


def test_read_tar_capped_does_not_read_a_member_over_the_cap():
    tar = build_tar(
        [("big.bin", tarfile.REGTYPE, b"x" * 100), ("ok.txt", tarfile.REGTYPE, b"y")]
    )
    original = tarfile.TarFile.extractfile
    with open_tar(tar) as archive:
        with patch.object(
            tarfile.TarFile, "extractfile", autospec=True, side_effect=original
        ) as spy:
            result = read_tar_capped(archive, OutputCaps(50, 10), source="t")
    assert result == [("ok.txt", b"y")]
    assert [call.args[1].name for call in spy.call_args_list] == ["ok.txt"]


def test_read_tar_capped_works_on_a_stream():
    tar = build_tar([("a.txt", tarfile.REGTYPE, b"1"), ("b.txt", tarfile.REGTYPE, b"2")])
    with open_tar(tar, "r|*") as archive:
        assert read_tar_capped(archive, OutputCaps(50, 100), source="t") == [
            ("a.txt", b"1"),
            ("b.txt", b"2"),
        ]


@pytest.mark.parametrize("name", ["/abs", "../x", "a/../../x"])
def test_unsafe_names_raise(name):
    with pytest.raises(UnsafeOutputPath):
        check_member_name(name)


def test_unsafe_member_raises_from_the_reader():
    tar = build_tar([("../evil", tarfile.REGTYPE, b"x")])
    with open_tar(tar) as archive:
        with pytest.raises(UnsafeOutputPath):
            read_tar_capped(archive, OutputCaps(50, 100), source="t")


def test_drops_log_one_warning_summary(monkeypatch):
    calls = []
    monkeypatch.setattr(output_caps, "logger", SimpleNamespace(warning=calls.append))
    entries = [(f"f{i}", b"x") for i in range(5)]

    assert len(cap_entries(entries, OutputCaps(2, 100), source="docker")) == 2
    assert len(calls) == 1
    assert "3" in calls[0] and "docker" in calls[0]

    calls.clear()
    cap_entries(entries[:2], OutputCaps(2, 100), source="docker")
    assert calls == []


def test_cap_entries_applies_the_same_rules():
    entries = [("a", b"123456"), ("b", b"1234"), ("c", b"1"), ("d", b"")]
    assert cap_entries(entries, OutputCaps(3, 10), source="t") == [
        ("a", b"123456"),
        ("b", b"1234"),
        ("d", b""),
    ]
