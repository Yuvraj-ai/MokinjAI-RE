"""Tests for fileops.kinds: content kinds shared with file_sniff and the store."""

import io
import zipfile

import pytest

from app.services import chat_files, file_sniff
from app.services.sandbox.fileops import kinds


def _zip(names: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in names:
            zf.writestr(name, "<x/>")
    return buf.getvalue()


CASES = [
    b"\x89PNG\r\n\x1a\n" + b"0" * 20,
    b"\xff\xd8\xff\xe0" + b"0" * 20,
    b"RIFF\x00\x00\x00\x00WEBPVP8 ",
    b"GIF89a" + b"0" * 10,
    b"%PDF-1.7\n",
    _zip(["[Content_Types].xml", "word/document.xml"]),
    _zip(["[Content_Types].xml", "xl/workbook.xml"]),
    _zip(["[Content_Types].xml", "ppt/presentation.xml"]),
    _zip(["a.txt"]),
    b"hello\nworld\n",
    b"\x00\x01\x02binary",
    b"",
]


@pytest.mark.parametrize("data", CASES)
def test_content_family_cases_match_file_sniff(data):
    assert kinds.content_family(data) == file_sniff.content_family(data)


def test_kind_of_zip_and_ole():
    assert kinds.kind_of(_zip(["a.txt"])) == "zip"
    assert kinds.kind_of(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600) == "ole"
    assert kinds.kind_of(b"\x00\x01\x02random") == "binary"
    assert kinds.kind_of(b"plain text") == "text"
    assert kinds.kind_of(b"%PDF-1.4") == "pdf"


@pytest.mark.parametrize("name", ["a.csv", "a.md", "a.txt", "a.json", "a.html", "a.svg"])
def test_mime_for_matches_the_store_map(name):
    allow = file_sniff.CHAT_UPLOAD_MIME_TYPES | {"application/json"}
    assert kinds.mime_for("text", name) == file_sniff.sniff_family(b"x", allow, filename=name)


def test_deliverable_families_match_the_store_allow_list():
    non_text = {kinds.FAMILY_MIME[f] for f in kinds.DELIVERABLE_FAMILIES - {"text"}}
    stored = {
        m
        for m in chat_files._GENERATED_MIME_TYPES
        if not m.startswith("text/") and m != "application/json"
    }
    assert non_text == stored
    for name in ("a.csv", "a.md", "a.markdown", "a.txt", "a.json", "a.html"):
        assert kinds.mime_for("text", name) in chat_files._GENERATED_MIME_TYPES
