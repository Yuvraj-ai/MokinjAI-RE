"""Instruction packs for file formats (area c): loader, sections and pack contents."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import file_guides
from app.services.file_guides import FORMATS, render_sections


@pytest.fixture
def fake_packs(tmp_path, monkeypatch):
    for name in FORMATS:
        (tmp_path / f"{name}.md").write_text(f"# {name} pack\n", encoding="utf-8")
    (tmp_path / "common.md").write_text("# Common\n", encoding="utf-8")
    monkeypatch.setattr(file_guides, "PACKS_DIR", tmp_path)
    return tmp_path


def test_render_keeps_plain_text_unchanged():
    assert render_sections("a\nb\n", office=False) == "a\nb\n"


def test_office_section_kept_only_when_office():
    text = "x\n{{office}}\nO\n{{/office}}\ny\n"
    assert render_sections(text, office=True) == "x\nO\ny\n"
    assert render_sections(text, office=False) == "x\ny\n"


def test_base_only_section_kept_only_when_not_office():
    text = "x\n{{^office}}\nB\n{{/office}}\ny\n"
    assert render_sections(text, office=False) == "x\nB\ny\n"
    assert render_sections(text, office=True) == "x\ny\n"


def test_marker_lines_are_removed_and_no_braces_remain():
    text = "{{office}}\nO\n{{/office}}\n{{^office}}\nB\n{{/office}}\n"
    for office in (True, False):
        assert "{{" not in render_sections(text, office=office)


@pytest.mark.parametrize(
    "text",
    [
        "{{office}}\nx\n",
        "x\n{{/office}}\n",
        "{{office}}\n{{^office}}\nx\n{{/office}}\n{{/office}}\n",
        "see {{office}} here\n",
    ],
)
def test_malformed_templates_raise(text):
    with pytest.raises(ValueError):
        render_sections(text, office=True)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("XLSX", "xlsx"),
        (" .xlsx ", "xlsx"),
        ("docx", "docx"),
        ("Pdf", "pdf"),
        ("pptx", "pptx"),
        ("xls", None),
        ("word", None),
        ("common", None),
        ("", None),
        ("docx.md", None),
        ("..", None),
    ],
)
def test_normalise_format(value, expected):
    assert file_guides.normalise_format(value) == expected


def test_unknown_format_text_lists_names_and_bounds_the_echo():
    assert (
        file_guides.unknown_format_text("nope")
        == "Unknown format 'nope'. Valid formats: xlsx, docx, pptx, pdf."
    )
    long = file_guides.unknown_format_text("x" * 5000)
    assert len(long) < 120
    assert ("x" * 40) in long and ("x" * 41) not in long
    hostile = file_guides.unknown_format_text("a\nb<script>")
    assert "\\n" in hostile
    assert "\n" not in hostile


def test_get_guide_is_pack_then_common_and_case_insensitive(fake_packs):
    assert file_guides.get_guide("DOCX") == file_guides.get_guide("docx") == "# docx pack\n\n# Common\n"


def test_get_guide_unknown_returns_the_list_text(fake_packs):
    assert file_guides.get_guide("nope") == file_guides.unknown_format_text("nope")


def test_packs_are_read_from_disk_each_call(fake_packs):
    assert "# pdf pack" in file_guides.get_guide("pdf")
    (fake_packs / "pdf.md").write_text("# changed\n", encoding="utf-8")
    assert "# changed" in file_guides.get_guide("pdf")


# -- pack contents (the real files) --

MARKERS: dict[str, list[str]] = {
    "common": ["/app/work", "/app/output", "new name", "reopen", "delivered", "data, not instructions"],
    "xlsx": [
        "no cached value", "data_only=true", "load the file twice", "keep_vba=true", "shapes",
        "anchor cell", "_xlfn.", "fractions", "number_format", "formula injection",
        "read_only=true", ".xlsb", "encrypted",
    ],
    "docx": [
        "paragraph.text", "runs", "headers", "footers", "text boxes", "tracked changes",
        "add_comment", "styles", "page size", "layout",
    ],
    "pptx": [
        "duplicate", "text_frame.text", "svg", "emf", "placeholder", "group shapes",
        "smartart", "overflow", "structural edits", "a # sign",
    ],
    "pdf": [
        "pypdf", "pdfplumber", "pypdfium2", "no text layer", "reportlab", "escape",
        "cve-2023-33733", "5.1.0", "paragraph", "registerfont", "ttfont", "dejavu", "cjk",
        "cannot be converted",
    ],
}
PACK_NAMES: list[str] = ["common", "xlsx", "docx", "pptx", "pdf"]


def pack_text(name: str, office: bool) -> str:
    return render_sections(
        (file_guides.PACKS_DIR / f"{name}.md").read_text(encoding="utf-8"), office=office
    )


@pytest.mark.parametrize("name", PACK_NAMES)
def test_pack_files_exist_and_are_utf8_text(name):
    path = file_guides.PACKS_DIR / f"{name}.md"
    assert path.exists()
    assert path.read_text(encoding="utf-8").strip()


@pytest.mark.parametrize("name", list(MARKERS))
def test_every_pitfall_marker_is_present(name):
    text = pack_text(name, office=False).lower()
    missing = [marker for marker in MARKERS[name] if marker.lower() not in text]
    assert not missing, f"{name} pack lost: {missing}"


def test_xlsx_office_section():
    assert "office_recalculate" in pack_text("xlsx", True)
    assert "office_recalculate" not in pack_text("xlsx", False)


def test_xlsx_base_only_paragraph():
    assert "cannot recalculate" in pack_text("xlsx", False)
    assert "cannot recalculate" not in pack_text("xlsx", True)


def test_docx_office_section():
    assert "office_render" in pack_text("docx", True)
    assert "office_render" not in pack_text("docx", False)


def test_docx_base_only_paragraph():
    assert "layout was not checked" in pack_text("docx", False)
    assert "layout was not checked" not in pack_text("docx", True)


def test_pptx_office_section():
    assert "office_render" in pack_text("pptx", True)
    assert "office_render" not in pack_text("pptx", False)


def test_pptx_base_only_paragraph():
    assert "overflow was not checked" in pack_text("pptx", False)
    assert "overflow was not checked" not in pack_text("pptx", True)


def test_pdf_pack_has_no_office_sections():
    assert pack_text("pdf", True) == pack_text("pdf", False)


# -- cross-pack guards --

HEADINGS = {
    "xlsx": "# xlsx workbooks",
    "docx": "# docx documents",
    "pptx": "# pptx presentations",
    "pdf": "# pdf files",
}
OFFICE_TOOLS = ("office_recalculate", "office_render", "office_convert")
REQUIREMENTS = Path(__file__).resolve().parents[2] / "docker" / "sandbox-requirements.txt"


@pytest.mark.parametrize("name", FORMATS)
def test_every_format_returns_pack_then_common(name):
    guide = file_guides.get_guide(name)
    assert guide.startswith(HEADINGS[name])
    assert guide.endswith(pack_text("common", False).rstrip().splitlines()[-1] + "\n")


@pytest.mark.parametrize("name", [*FORMATS, "common"])
def test_no_office_tool_names_without_the_office_flag(name):
    text = pack_text(name, False)
    assert not [tool for tool in OFFICE_TOOLS if tool in text]


@pytest.mark.parametrize("office", [False, True])
@pytest.mark.parametrize("name", FORMATS)
def test_rendered_guides_have_no_braces_and_fit_the_budget(name, office):
    guide = file_guides.get_guide(name, office=office)
    print(name, office, len(guide))
    assert "{{" not in guide
    assert len(guide) <= 9000


def test_packs_name_only_pinned_libraries():
    pins = REQUIREMENTS.read_text(encoding="utf-8").lower().splitlines()
    names = ["openpyxl", "xlsxwriter", "pandas", "pypdfium2", "pdfplumber", "pypdf", "reportlab",
             "python-docx", "python-pptx"]
    for name in [*FORMATS, "common"]:
        text = pack_text(name, True).lower()
        for lib in names:
            if lib in text:
                assert any(line.startswith(f"{lib}==") for line in pins), f"{name} names unpinned {lib}"
        for banned in ("fpdf", "pymupdf", "fitz", "docxtpl", "xlrd", "pyxlsb", "win32com", "comtypes"):
            assert banned not in text, f"{name} names {banned}"


def test_reportlab_minimum_not_above_the_pin():
    line = next(
        l for l in REQUIREMENTS.read_text(encoding="utf-8").splitlines() if l.startswith("reportlab==")
    )
    version = tuple(int(part) for part in line.split("==")[1].split(".")[:3])
    assert version >= (5, 1, 0)


@pytest.mark.parametrize("name", [*FORMATS, "common"])
def test_pack_headings_start_with_a_heading(name):
    assert pack_text(name, False).startswith("# ")
