"""The frontend's preview and library-save type lists mirror the server's (previews spec R10)."""

import re
from pathlib import Path

import pytest

from app.services import chat_files
from app.services.chat_files import preview_kind_for
from app.services.uploads import ALLOWED_UPLOAD_MIME_TYPES

SOURCE = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "filePreview.ts"
PROBES = {
    "image/svg+xml",
    "text/html",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/zip",
    "",
}


@pytest.fixture(scope="module")
def source() -> str:
    if not SOURCE.exists():
        pytest.skip("frontend/src/lib/filePreview.ts not found")
    return SOURCE.read_text()


def _array(source: str, name: str) -> set[str]:
    match = re.search(rf"export const {name}\s*=\s*\[(.*?)\]\s*as const", source, re.S)
    assert match, f"{name} not found in filePreview.ts"
    return set(re.findall(r"'([^']+)'", match.group(1)))


def _pdf(source: str) -> str:
    match = re.search(r"PDF_TYPE\s*=\s*'([^']+)'", source)
    assert match, "PDF_TYPE not found in filePreview.ts"
    return match.group(1)


def _server_types() -> set[str]:
    return (
        set(chat_files._IMAGE_TYPES)
        | set(chat_files._DOCUMENT_TYPES)
        | set(chat_files._TEXT_PREVIEW_TYPES)
        | {"application/pdf", "text/csv", chat_files.XLSX}
    )


def test_image_text_table_pdf_sets_match_the_server(source):
    frontend = {
        "image": _array(source, "IMAGE_PREVIEW_TYPES"),
        "text": _array(source, "TEXT_PREVIEW_TYPES"),
        "table": _array(source, "TABLE_PREVIEW_TYPES"),
        "pdf": {_pdf(source)},
    }
    kind_of = {mime: kind for kind, mimes in frontend.items() for mime in mimes}
    # Both directions: every type the server knows and every type the frontend lists.
    for mime in _server_types() | set(kind_of) | PROBES:
        assert kind_of.get(mime) == preview_kind_for(mime), mime


def test_library_save_set_equals_the_library_allow_list(source):
    assert _array(source, "LIBRARY_SAVE_TYPES") == set(ALLOWED_UPLOAD_MIME_TYPES)
