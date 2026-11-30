"""fileops validators (file store spec R5)."""

import ast
import struct
import sys
import zipfile
from pathlib import Path

import pytest

from app.services.sandbox import fileops
from app.services.sandbox.fileops import (
    MAX_ZIP_ENTRIES,
    FileOpsError,
    is_encrypted,
    is_macro_enabled,
    strict_json,
    strict_utf8,
    zip_entry_count,
    zip_precheck,
)
from unit_tests.file_samples import (
    cfb_encrypted,
    minimal_docx,
    zip_bytes,
    zip_with_lying_count,
)

EOCD = b"PK\x05\x06"


def _eocd_pos(data: bytes) -> int:
    return data.rfind(EOCD)


def _no_zipfile(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("zipfile.ZipFile must not be built")

    monkeypatch.setattr(zipfile, "ZipFile", boom)


def test_zip_precheck_accepts_a_small_valid_ooxml_zip():
    zip_precheck(minimal_docx())


def test_zip_precheck_rejects_more_entries_than_the_limit():
    data = zip_bytes({f"e{i}": b"" for i in range(6)})
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(data, max_entries=5)
    assert exc.value.code == "zip_too_many_entries"


def test_zip_precheck_rejects_declared_total_uncompressed_over_the_limit():
    data = zip_bytes({"a.bin": b"x" * 2000})
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(data, max_uncompressed=1000)
    assert exc.value.code == "zip_too_large"


def test_zip_precheck_rejects_a_high_ratio_entry():
    data = zip_bytes({"a.bin": b"\x00" * (2 * 1024 * 1024)}, deflate=True)
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(data, max_ratio=100)
    assert exc.value.code == "zip_ratio"


@pytest.mark.parametrize("name", ["../x", "/abs", "a\\..\\b", "C:/x"])
def test_zip_precheck_rejects_path_traversal_and_absolute_names(name):
    data = zip_bytes({name: b"x"})
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(data)
    assert exc.value.code == "zip_unsafe_name"


def test_zip_precheck_rejects_a_non_zip_and_a_truncated_zip():
    for data in (b"not a zip at all", minimal_docx()[:-10]):
        with pytest.raises(FileOpsError) as exc:
            zip_precheck(data)
        assert exc.value.code == "zip_invalid"


def test_zip_entry_count_counts_the_records_without_building_a_zipfile(monkeypatch):
    data = zip_bytes({f"e{i}": b"x" for i in range(7)}, comment=b"a comment")
    _no_zipfile(monkeypatch)
    assert zip_entry_count(data) == 7
    assert zip_entry_count(b"hello") is None


def test_zip_entry_count_ignores_a_lying_end_record_count(monkeypatch):
    data = zip_with_lying_count(20_000, claimed=1)
    _no_zipfile(monkeypatch)
    assert zip_entry_count(data) > MAX_ZIP_ENTRIES
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(data)
    assert exc.value.code == "zip_too_many_entries"


def test_zip_entry_count_returns_none_for_a_broken_central_directory():
    data = bytearray(zip_bytes({"a": b"1", "b": b"2"}))
    pos = _eocd_pos(bytes(data))
    size_cd = struct.unpack_from("<I", data, pos + 12)[0]
    start = pos - size_cd
    # signature of the first record is not PK\x01\x02
    bad_sig = bytearray(data)
    bad_sig[start : start + 4] = b"PK\x09\x09"
    assert zip_entry_count(bytes(bad_sig)) is None
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(bytes(bad_sig))
    assert exc.value.code == "zip_invalid"
    # size_cd claims more than the records hold: the walk overruns
    overrun = bytearray(data)
    struct.pack_into("<I", overrun, pos + 12, size_cd + 7)
    assert zip_entry_count(bytes(overrun)) is None
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(bytes(overrun))
    assert exc.value.code == "zip_invalid"


def test_zip_entry_count_treats_a_zip64_marker_as_too_many():
    data = bytearray(zip_bytes({"a": b"1"}))
    pos = _eocd_pos(bytes(data))
    struct.pack_into("<HH", data, pos + 8, 0xFFFF, 0xFFFF)
    assert zip_entry_count(bytes(data)) > MAX_ZIP_ENTRIES
    data2 = bytearray(zip_bytes({"a": b"1"}))
    struct.pack_into("<I", data2, pos + 16, 0xFFFFFFFF)  # cd_offset marker
    assert zip_entry_count(bytes(data2)) > MAX_ZIP_ENTRIES


def test_zip_entry_count_does_not_trust_a_patched_cd_offset():
    data = bytearray(zip_bytes({f"e{i}": b"x" for i in range(4)}))
    pos = _eocd_pos(bytes(data))
    struct.pack_into("<I", data, pos + 16, 3)  # lying cd_offset
    assert zip_entry_count(bytes(data)) == 4
    # the same archive must not slip through precheck as valid-with-different-count
    try:
        zip_precheck(bytes(data))
    except FileOpsError as e:
        assert e.code == "zip_invalid"


def test_zip_entry_count_refuses_a_fake_end_record_inside_the_archive_comment():
    base = zip_bytes({f"e{i}": b"x" for i in range(3)})
    pos = _eocd_pos(base)
    # a fake end record (size_cd=100 points at no central directory) in the comment
    fake = EOCD + struct.pack("<HHHHIIH", 0, 0, 1, 1, 100, 0, 0)
    data = bytearray(base)
    struct.pack_into("<H", data, pos + 20, len(fake))
    data += fake
    assert zip_entry_count(bytes(data)) is None
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(bytes(data))
    assert exc.value.code == "zip_invalid"


def test_zip_entry_count_requires_the_walk_to_end_at_the_end_record():
    data = bytearray(zip_bytes({"a": b"1", "b": b"2"}))
    pos = _eocd_pos(bytes(data))
    size_cd = struct.unpack_from("<I", data, pos + 12)[0]
    # size_cd smaller than the real directory: walk starts mid-directory
    struct.pack_into("<I", data, pos + 12, size_cd - 1)
    assert zip_entry_count(bytes(data)) is None


def _zip64_locator_zip(n_entries: int) -> bytes:
    """Zip whose plain end record is all zero but a Zip64 locator holds the truth."""
    base = zip_bytes({f"e{i}": b"x" for i in range(n_entries)})
    pos = _eocd_pos(base)
    total, size_cd, cd_offset = struct.unpack_from("<HII", base, pos + 10)
    z64 = struct.pack(
        "<4sQHHIIQQQQ", b"PK\x06\x06", 44, 45, 45, 0, 0, total, total, size_cd, cd_offset
    )
    locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, pos, 1)
    zero_eocd = struct.pack("<4sHHHHIIH", EOCD, 0, 0, 0, 0, 0, 0, 0)
    return base[:pos] + z64 + locator + zero_eocd


def test_zip_entry_count_treats_a_zip64_locator_as_too_many():
    assert zip_entry_count(_zip64_locator_zip(3)) > MAX_ZIP_ENTRIES


def test_zip_precheck_rejects_a_zip64_locator_before_building_a_zipfile(monkeypatch):
    data = _zip64_locator_zip(3)
    _no_zipfile(monkeypatch)
    with pytest.raises(FileOpsError) as exc:
        zip_precheck(data)
    assert exc.value.code == "zip_too_many_entries"


def test_zip_entry_count_handles_data_prepended_to_the_archive():
    base = zip_bytes({f"e{i}": b"x" for i in range(5)})
    # prepended bytes make the stored cd_offset wrong; zipfile reads the
    # directory at eocd_pos - size_cd, and so must the count
    assert zip_entry_count(b"JUNK" * 10 + base) == 5


def test_is_encrypted_detects_cfb_with_encryption_info():
    assert is_encrypted(cfb_encrypted()) is True
    enc_pkg = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "EncryptedPackage".encode("utf-16-le")
    assert is_encrypted(enc_pkg) is True


def test_is_encrypted_is_false_for_a_plain_zip_and_text():
    assert is_encrypted(minimal_docx()) is False
    assert is_encrypted(b"hello") is False
    assert is_encrypted(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64) is False


def test_is_macro_enabled_ignores_case_and_directory():
    assert is_macro_enabled(zip_bytes({"XL/VBAProject.BIN": b"x"})) is True
    assert is_macro_enabled(zip_bytes({"word/vbaProject.bin": b"x"})) is True


def test_is_macro_enabled_by_vba_project_part():
    assert is_macro_enabled(zip_bytes({"[Content_Types].xml": b"<Types/>", "ppt/vbaProject.bin": b"x"})) is True


def test_is_macro_enabled_by_content_type_even_when_named_docx():
    ct = b'<Types><Override ContentType="application/vnd.ms-word.document.macroEnabled.main+xml"/></Types>'
    assert is_macro_enabled(zip_bytes({"[Content_Types].xml": ct, "word/document.xml": b"<d/>"})) is True


def _ct_zip(mutate) -> bytes:
    """A deflated zip with a [Content_Types].xml entry, then ``mutate(bytes)``."""
    ct = b"<Types>" + b'<Default Extension="xml" ContentType="application/xml"/>' * 40 + b"</Types>"
    return mutate(zip_bytes({"[Content_Types].xml": ct, "word/document.xml": b"<d/>"}, deflate=True))


def _corrupt_ct_stream(data: bytes) -> bytes:
    start = data.index(b"[Content_Types].xml") + len(b"[Content_Types].xml") + 2
    buf = bytearray(data)
    for i in range(start, start + 12):
        buf[i] ^= 0xFF
    return bytes(buf)


def test_is_macro_enabled_refuses_a_corrupt_content_types_stream():
    with pytest.raises(FileOpsError) as exc:
        is_macro_enabled(_ct_zip(_corrupt_ct_stream))
    assert exc.value.code == "zip_invalid"


def test_is_macro_enabled_refuses_a_truncated_content_types_stream(monkeypatch):
    def boom(self, *a, **k):
        raise EOFError("truncated")

    monkeypatch.setattr(zipfile.ZipExtFile, "read", boom)
    with pytest.raises(FileOpsError) as exc:
        is_macro_enabled(_ct_zip(lambda d: d))
    assert exc.value.code == "zip_invalid"


def test_is_macro_enabled_refuses_an_encrypted_content_types_entry():
    def encrypt(data: bytes) -> bytes:
        buf = bytearray(data)
        # set the general-purpose "encrypted" bit in local and central headers
        for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            i = 0
            while (i := data.find(sig, i)) != -1:
                buf[i + off] |= 0x01
                i += 4
        return bytes(buf)

    with pytest.raises(FileOpsError) as exc:
        is_macro_enabled(_ct_zip(encrypt))
    assert exc.value.code == "zip_invalid"


def test_is_macro_enabled_is_false_for_a_plain_docx_and_for_non_zip():
    assert is_macro_enabled(minimal_docx()) is False
    assert is_macro_enabled(b"not a zip") is False


def test_strict_utf8_rejects_nul_and_invalid_sequences():
    with pytest.raises(FileOpsError) as exc:
        strict_utf8(b"ab\x00cd")
    assert exc.value.code == "nul_byte"
    with pytest.raises(FileOpsError) as exc:
        strict_utf8(b"\xff\xfe\xfa")
    assert exc.value.code == "not_utf8"


def test_strict_utf8_accepts_a_bom_and_multibyte_text():
    assert strict_utf8("\ufeffhéllo ✓".encode("utf-8")).endswith("héllo ✓")


def test_strict_json_rejects_malformed_json():
    with pytest.raises(FileOpsError) as exc:
        strict_json(b'{"a": ')
    assert exc.value.code == "not_json"


def test_strict_json_accepts_valid_json():
    assert strict_json(b'{"a": [1, 2]}') == {"a": [1, 2]}


def test_fileops_imports_only_the_standard_library():
    """Module-scope imports are stdlib or siblings; the image's libraries load lazily, inside functions."""
    LAZY_LIBRARIES = {"openpyxl", "docx", "pptx", "pypdf", "pdfplumber", "pypdfium2", "PIL", "defusedxml"}
    root = Path(fileops.__file__).parent
    files = list(root.rglob("*.py"))
    siblings = {p.stem for p in root.glob("*.py")} | {p.name for p in root.iterdir() if p.is_dir()}
    assert files
    for path in files:
        tree = ast.parse(path.read_text())
        inside_functions = {
            id(inner)
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            for inner in ast.walk(node)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    lazy = id(node) in inside_functions and top in LAZY_LIBRARIES
                    assert top in sys.stdlib_module_names or lazy, (path.name, alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    top = node.module.split(".")[0]
                    lazy = id(node) in inside_functions and top in LAZY_LIBRARIES
                    assert top in sys.stdlib_module_names or lazy, (path.name, node.module)
                else:
                    assert node.module is None or node.module.split(".")[0] in siblings, (path.name, node.module)
