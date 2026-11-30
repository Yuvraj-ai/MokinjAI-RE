"""file_sniff (file store spec R6)."""

import zipfile

import pytest

from app.services import file_sniff
from app.services.file_sniff import (
    CHAT_UPLOAD_MIME_TYPES,
    DOCX,
    PPTX,
    XLSX,
    FileInvalidError,
    FileTypeError,
    content_family,
    sniff_family,
    strict_validate,
)
from unit_tests.file_samples import (
    cfb_encrypted,
    exe_bytes,
    gif_bytes,
    jpeg_bytes,
    minimal_docx,
    minimal_pptx,
    minimal_xlsx_stub,
    pdf_bytes,
    png_bytes,
    webp_bytes,
    zip_bytes,
    zip_with_lying_count,
)

# The Task 5 library list, spelled out so this module does not depend on it.
LIBRARY = frozenset(
    {
        "text/plain",
        "text/markdown",
        "text/csv",
        "application/json",
        "application/pdf",
        DOCX,
        XLSX,
        PPTX,
        "image/png",
        "image/jpeg",
        "image/webp",
    }
)


@pytest.mark.parametrize(
    ("data", "family"),
    [
        (png_bytes(), "png"),
        (jpeg_bytes(), "jpeg"),
        (webp_bytes(), "webp"),
        (gif_bytes(), "gif"),
        (pdf_bytes(), "pdf"),
        (minimal_docx(), "docx"),
        (minimal_xlsx_stub(), "xlsx"),
        (minimal_pptx(), "pptx"),
        (b"a,b\n1,2", "text"),
        (exe_bytes(), "binary"),
        (b"hello\x00world", "binary"),
    ],
)
def test_content_family_by_magic_bytes(data, family):
    assert content_family(data) == family


def test_a_zip_without_content_types_is_not_an_office_file():
    assert content_family(zip_bytes({"word/document.xml": b"<w/>"})) == "binary"


def test_a_truncated_or_corrupt_zip_is_binary():
    cut = minimal_docx()[: len(minimal_docx()) // 2]
    for data in (b"PK\x03\x04" + b"junk", cut):
        assert content_family(data) == "binary"
        with pytest.raises(FileTypeError) as exc:
            sniff_family(data, LIBRARY, declared=DOCX)
        assert exc.value.detail == "type_mismatch"


def test_a_pdf_header_followed_by_a_zip_is_pdf_family():
    data = pdf_bytes() + minimal_docx()
    assert content_family(data) == "pdf"
    with pytest.raises(FileTypeError) as exc:
        sniff_family(data, LIBRARY, declared=DOCX)
    assert exc.value.detail == "type_mismatch"


def test_a_zip_with_too_many_entries_is_not_opened(monkeypatch):
    data = zip_bytes({"[Content_Types].xml": b"<T/>", "word/document.xml": b"<w/>", "a": b"", "b": b"", "c": b""})
    from app.services.sandbox.fileops import kinds

    monkeypatch.setattr(kinds, "MAX_ZIP_ENTRIES", 3)  # the limit is read where content_family now lives

    def boom(*args, **kwargs):
        raise AssertionError("zip must not be opened")

    monkeypatch.setattr(zipfile, "ZipFile", boom)
    assert content_family(data) == "binary"


def test_a_zip_with_a_lying_end_record_count_is_not_opened(monkeypatch):
    data = zip_with_lying_count(20_000, claimed=1)

    def boom(*args, **kwargs):
        raise AssertionError("zip must not be opened")

    monkeypatch.setattr(zipfile, "ZipFile", boom)
    assert content_family(data) == "binary"
    with pytest.raises(FileTypeError) as exc:
        sniff_family(data, LIBRARY, declared=DOCX)
    assert exc.value.detail == "type_mismatch"


def test_sniff_family_returns_the_matching_type_for_each_family():
    assert sniff_family(minimal_docx(), LIBRARY) == DOCX
    assert sniff_family(png_bytes(), LIBRARY) == "image/png"
    assert sniff_family(pdf_bytes(), LIBRARY) == "application/pdf"


def test_sniff_family_rejects_an_executable_declared_as_pdf():
    with pytest.raises(FileTypeError) as exc:
        sniff_family(exe_bytes(), LIBRARY, declared="application/pdf")
    assert exc.value.detail == "type_mismatch"


def test_sniff_family_rejects_a_png_declared_as_jpeg():
    with pytest.raises(FileTypeError) as exc:
        sniff_family(png_bytes(), LIBRARY, declared="image/jpeg")
    assert exc.value.detail == "type_mismatch"


def test_sniff_family_rejects_pdf_bytes_declared_as_text_plain():
    with pytest.raises(FileTypeError) as exc:
        sniff_family(pdf_bytes(), LIBRARY, declared="text/plain")
    assert exc.value.detail == "type_mismatch"


def test_sniff_family_rejects_a_gif_on_the_library_list():
    with pytest.raises(FileTypeError) as exc:
        sniff_family(gif_bytes(), LIBRARY, declared="image/gif")
    assert exc.value.detail == "type_not_allowed"


def test_sniff_family_rejects_an_encrypted_office_file_with_its_own_code():
    with pytest.raises(FileTypeError) as exc:
        sniff_family(cfb_encrypted(), LIBRARY, declared=DOCX)
    assert exc.value.detail == "encrypted_file"


def test_library_type_check_accepts_a_latin1_csv_and_malformed_json():
    assert sniff_family(b"caf\xe9,1\n", LIBRARY, declared="text/csv") == "text/csv"
    assert sniff_family(b"{not json", LIBRARY, declared="application/json") == "application/json"


@pytest.mark.parametrize(
    ("name", "mime"),
    [
        ("x.csv", "text/csv"),
        ("x.md", "text/markdown"),
        ("x.txt", "text/plain"),
        ("x.dat", "text/plain"),
        ("x.html", "text/plain"),
    ],
)
def test_chat_detection_picks_the_text_type_by_extension(name, mime):
    assert sniff_family(b"a,b\n1,2\n", CHAT_UPLOAD_MIME_TYPES, filename=name) == mime


def test_chat_detection_refuses_json():
    with pytest.raises(FileTypeError) as exc:
        sniff_family(b'{"a":1}', CHAT_UPLOAD_MIME_TYPES, filename="a.json")
    assert exc.value.detail == "type_not_allowed"


def test_chat_detection_follows_the_content_not_the_filename():
    assert sniff_family(pdf_bytes(), CHAT_UPLOAD_MIME_TYPES, filename="x.txt") == "application/pdf"


def test_chat_allow_list_equals_the_owner_list():
    assert CHAT_UPLOAD_MIME_TYPES == frozenset(
        {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "application/pdf",
            "text/csv",
            "text/plain",
            "text/markdown",
            "image/png",
            "image/jpeg",
            "image/webp",
            "image/gif",
        }
    )
    assert "application/json" not in CHAT_UPLOAD_MIME_TYPES


def test_strict_validate_rejects_a_latin1_csv_for_chat():
    with pytest.raises(FileInvalidError) as exc:
        strict_validate(b"caf\xe9,1\n", "text/csv")
    assert exc.value.detail == "invalid_file: not_utf8"


def test_strict_validate_accepts_utf8_csv_and_markdown():
    strict_validate("café,1\n".encode(), "text/csv")
    strict_validate("# título\n".encode(), "text/markdown")
    strict_validate(b"plain", "text/plain")


def test_strict_validate_rejects_malformed_json():
    with pytest.raises(FileInvalidError) as exc:
        strict_validate(b"{not json", "application/json")
    assert exc.value.detail == "invalid_file: not_json"


def test_strict_validate_runs_the_zip_precheck_on_ooxml():
    data = zip_bytes({f"e{i}": b"" for i in range(10_001)})
    with pytest.raises(FileInvalidError) as exc:
        strict_validate(data, DOCX)
    assert exc.value.detail == "invalid_file: zip_too_many_entries"


def test_strict_validate_does_nothing_for_pdf_and_images():
    strict_validate(b"\x00\xff garbage", "application/pdf")
    strict_validate(b"\x00\xff garbage", "image/png")
