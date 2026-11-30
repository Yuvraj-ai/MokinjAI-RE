"""Tests for fileops.validate: output validation by name and sniffed content (stdlib checks)."""

import io
import os
import sys
import zipfile

import pytest

from app.services.sandbox.fileops import validate
from app.services.sandbox.fileops.validators import FileOpsError

CFB = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def make(tmp_path, name, data):
    path = tmp_path / "f.bin"
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return str(path), name


def zip_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def check(tmp_path, name, data):
    real, shown = make(tmp_path, name, data)
    return validate.validate_output(real, shown)


@pytest.mark.parametrize(
    "name",
    ["sub/a.txt", ".hidden.txt", "a\x01b.txt", "a" * 117 + ".txt", ".a.md.12.tmp"],
)
def test_bad_names(tmp_path, name):
    assert check(tmp_path, name, "text") == "bad_name"


def test_name_of_exactly_the_cap_passes(tmp_path):
    assert check(tmp_path, "a" * 116 + ".txt", "text") is None


def test_special_file_is_invalid_format(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("hello")
    link = tmp_path / "link.txt"
    os.symlink(target, link)
    assert validate.validate_output(str(link), "link.txt") == "invalid_format"
    assert target.read_text() == "hello"


def test_utf8_and_json(tmp_path):
    assert check(tmp_path, "a.txt", b"caf\xe9\n") == "not_utf8"
    assert check(tmp_path, "a.txt", b"ab\x00cd") == "invalid_format"
    assert check(tmp_path, "a.json", '{"a": 1} trailing') == "invalid_format"
    assert check(tmp_path, "a.json", '{"a": 1}') is None


def test_encrypted_by_content_for_any_extension(tmp_path):
    blob = CFB + b"\x00" * 64 + "EncryptionInfo".encode("utf-16-le") + b"\x00" * 64
    assert check(tmp_path, "a.txt", blob) == "encrypted"


def test_macro_by_content_not_by_name(tmp_path):
    macro = zip_bytes(
        {"[Content_Types].xml": b"<Types/>", "xl/workbook.xml": b"<w/>", "xl/vbaProject.bin": b"vba"}
    )
    assert check(tmp_path, "a.xlsx", macro) == "macro_file"
    plain = zip_bytes({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w/>"})
    assert check(tmp_path, "a.docm", plain) != "macro_file"


def test_zip_limits(tmp_path):
    bomb = zip_bytes({"[Content_Types].xml": b"<Types/>", "big.bin": b"\x00" * (20 * 2**20)})
    assert check(tmp_path, "a.zip", bomb) == "zip_limits"
    assert check(tmp_path, "a.zip", zip_bytes({"../evil": b"x"})) == "zip_limits"
    many = zip_bytes({f"f{i}.txt": b"" for i in range(10_001)})
    assert check(tmp_path, "a.zip", many) == "zip_limits"


def test_extension_must_match_content(tmp_path):
    assert check(tmp_path, "a.docx", "just text") == "invalid_format"
    assert check(tmp_path, "a.pdf", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32) == "invalid_format"


def test_undeliverable_families_are_invalid_format(tmp_path):
    assert check(tmp_path, "a.zip", zip_bytes({"x.txt": b"x"})) == "invalid_format"
    assert check(tmp_path, "a.doc", CFB + b"\x00" * 64) == "invalid_format"
    assert check(tmp_path, "a.bin", b"\x01\x02\x00\x03") == "invalid_format"
    assert validate.last_note == validate.UNDELIVERABLE_NOTE


@pytest.mark.parametrize("name", ["a.md", "a.csv", "a.json", "a.html", "a.svg"])
def test_deliverable_text_passes(tmp_path, name):
    body = "{}" if name.endswith("json") else "hello,world\n"
    assert check(tmp_path, name, body) is None


def test_unencodable_name_is_bad_name(tmp_path):
    real, _ = make(tmp_path, "x", "text")
    assert validate.validate_output(real, "a\udcff.txt") == "bad_name"


def test_validator_exception_is_invalid_format(tmp_path, monkeypatch):
    def boom(data):
        raise MemoryError

    monkeypatch.setattr(validate, "strict_utf8", boom)
    monkeypatch.setattr(validate, "strict_json", boom)
    assert check(tmp_path, "a.json", "{}") == "invalid_format"
    # the streaming text check is separate from strict_utf8; poison the family lookup too
    monkeypatch.setattr(validate.kinds, "kind_of", boom)
    assert check(tmp_path, "a.txt", "x") == "invalid_format"


def test_missing_library_makes_ooxml_output_invalid_format(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    minimal = zip_bytes({"[Content_Types].xml": b"<Types/>", "xl/workbook.xml": b"<workbook/>"})
    assert check(tmp_path, "a.xlsx", minimal) == "invalid_format"
    assert validate.NOTE_BACKEND == "cannot be checked on this sandbox backend"
    assert validate.last_note == validate.NOTE_BACKEND


def test_zip_output_is_mapped_not_read_into_memory(tmp_path, monkeypatch):
    """A ~90 MiB DOCX must not be copied into the kernel's memory (spec R11 memory bound)."""
    seen = []
    real_family = validate.kinds._office_family

    def spy(data):
        seen.append(type(data))
        return real_family(data)

    monkeypatch.setattr(validate.kinds, "_office_family", spy)
    macro = zip_bytes(
        {"[Content_Types].xml": b"<Types/>", "xl/workbook.xml": b"<w/>", "xl/vbaProject.bin": b"vba"}
    )
    assert check(tmp_path, "a.xlsx", macro) == "macro_file"
    assert seen and bytes not in seen


def test_zip_file_wraps_a_memory_map_as_a_seekable_file(tmp_path):
    """Python 3.12's mmap has no `seekable`, which `zipfile` needs to open a member."""
    import mmap

    from app.services.sandbox.fileops.validators import zip_file

    path = tmp_path / "a.zip"
    path.write_bytes(zip_bytes({"[Content_Types].xml": b"<Types/>"}))
    with open(path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
        wrapped = zip_file(mapped)
        assert wrapped is not mapped
        assert wrapped.seekable()
        with zipfile.ZipFile(wrapped) as archive, archive.open("[Content_Types].xml") as member:
            assert member.read() == b"<Types/>"


def test_validation_reads_only_a_header_for_the_encryption_check(tmp_path, monkeypatch):
    sizes = []
    real_check = validate.is_encrypted

    def spy(data):
        sizes.append(len(data))
        return real_check(data)

    monkeypatch.setattr(validate, "is_encrypted", spy)
    assert check(tmp_path, "big.txt", "a line of text\n" * (5 * 2**20 // 15 + 1)) is None
    assert sizes and max(sizes) <= 8 * 1024


def test_error_codes_from_validators_stay_in_the_closed_set(tmp_path, monkeypatch):
    def odd(data):
        raise FileOpsError("something_new", "x")

    monkeypatch.setattr(validate, "strict_json", odd)
    assert check(tmp_path, "a.json", "{}") == "invalid_format"
