"""Shared helpers for the office-image tests (module loaders, hostile inputs)."""

from __future__ import annotations

import importlib.util
import io
import struct
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

REPO = Path(__file__).resolve().parents[2]
OFFICE_DIR = REPO / "docker" / "office"


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_package_lock():
    return load_module(OFFICE_DIR / "package_lock.py", "office_package_lock")


def load_launcher():
    return load_module(OFFICE_DIR / "lo_launch.py", "office_lo_launch")


def load_trace_paths():
    return load_module(OFFICE_DIR / "trace_paths.py", "office_trace_paths")


def build_zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


_OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")


def ole_bytes(*, vba: bool = False, encrypted: bool = False) -> bytes:
    """A small OLE-looking blob: real magic, stream names as UTF-16 markers.

    Enough for name-based detection (VBA project, EncryptedPackage); not a
    document LibreOffice could open.
    """
    body = bytearray(_OLE_MAGIC + b"\x00" * 16 + struct.pack("<H", 0x3E))
    body += b"\x00" * 512
    if vba:
        body += "VBA".encode("utf-16-le") + b"\x00\x00"
        body += "_VBA_PROJECT".encode("utf-16-le") + b"\x00\x00"
    if encrypted:
        body += "EncryptedPackage".encode("utf-16-le") + b"\x00\x00"
        body += "EncryptionInfo".encode("utf-16-le") + b"\x00\x00"
    return bytes(body)


def make_xlsx_xml(path, cells) -> None:
    """Write a one-sheet xlsx by hand so cached values and error cells can be set.

    `cells` is a list of `(ref, kind, formula, value)`; `kind` is one of
    "n" (number), "str" (formula string result), "inline" (inline string),
    "b" (boolean) or "e" (error). `formula` may be None; `value` may be None
    (no cached value).
    """
    rows: dict[int, list[str]] = {}
    for ref, kind, formula, value in cells:
        row = int("".join(ch for ch in ref if ch.isdigit()))
        attrs = f' r="{ref}"'
        inner = ""
        if kind == "inline":
            attrs += ' t="inlineStr"'
            inner = f"<is><t>{escape(str(value))}</t></is>"
        else:
            if kind in ("str", "b", "e"):
                attrs += f' t="{kind}"'
            if formula is not None:
                inner += f"<f>{escape(formula)}</f>"
            if value is not None:
                inner += f"<v>{escape(str(value))}</v>"
        rows.setdefault(row, []).append(f"<c{attrs}>{inner}</c>")
    sheet_rows = "".join(
        f'<row r="{r}">{"".join(cs)}</row>' for r, cs in sorted(rows.items())
    )
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006"
    entries = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<Types xmlns="{pkg}/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"
        ).encode(),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<Relationships xmlns="{pkg}/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ).encode(),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<workbook xmlns="{ns}" xmlns:r="{rel}">'
            '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ).encode(),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<Relationships xmlns="{pkg}/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        ).encode(),
        "xl/worksheets/sheet1.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<worksheet xmlns="{ns}"><sheetData>{sheet_rows}</sheetData></worksheet>'
        ).encode(),
    }
    Path(path).write_bytes(build_zip(entries))


_ODS_MIME = "application/vnd.oasis.opendocument.spreadsheet"
_ODF_NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:script="urn:oasis:names:tc:opendocument:xmlns:script:1.0" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" '
    'xmlns:dom="http://www.w3.org/2001/xml-events" '
    'xmlns:ooo="http://openoffice.org/2004/office"'
)


def _ods_bytes(content: str, extra_manifest: str = "", extra: dict[str, bytes] | None = None) -> bytes:
    """A one-sheet ods from stdlib only; `mimetype` first and stored, as the format requires."""
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.2">'
        f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{_ODS_MIME}"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        f"{extra_manifest}</manifest:manifest>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", _ODS_MIME, compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/manifest.xml", manifest, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
        for name, data in (extra or {}).items():
            archive.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def _ods_content(value: int | float, scripts: str = "") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content {_ODF_NS} office:version="1.2">'
        f"{scripts}"
        "<office:body><office:spreadsheet>"
        '<table:table table:name="Sheet1"><table:table-row>'
        f'<table:table-cell office:value-type="float" office:value="{value}"/>'
        "</table:table-row></table:table>"
        "</office:spreadsheet></office:body></office:document-content>"
    )


def make_autorun_ods(marker_path: str) -> bytes:
    """An ods whose on-load event runs a Basic macro that writes `ran` to `marker_path`."""
    scripts = (
        "<office:scripts><office:event-listeners>"
        '<script:event-listener script:language="ooo:script" xlink:type="simple" '
        'script:event-name="dom:load" '
        'xlink:href="vnd.sun.star.script:Standard.Module1.Main?language=Basic&amp;location=document"/>'
        "</office:event-listeners></office:scripts>"
    )
    basic_dtd = '<!DOCTYPE {root} PUBLIC "-//OpenOffice.org//DTD OfficeDocument 1.0//EN" "{dtd}.dtd">'
    libraries = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        + basic_dtd.format(root="library:libraries", dtd="libraries")
        + '<library:libraries xmlns:library="http://openoffice.org/2000/library" '
        'xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<library:library library:name="Standard" library:link="false"/></library:libraries>'
    )
    library = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        + basic_dtd.format(root="library:library", dtd="library")
        + '<library:library xmlns:library="http://openoffice.org/2000/library" '
        'library:name="Standard" library:readonly="false" library:passwordprotected="false">'
        '<library:element library:name="Module1"/></library:library>'
    )
    code = (
        "REM  *****  BASIC  *****\n"
        "Sub Main\n"
        "  Dim n As Integer\n"
        "  n = FreeFile\n"
        f'  Open "{marker_path}" For Output As #n\n'
        '  Print #n, "ran"\n'
        "  Close #n\n"
        "End Sub\n"
    )
    module = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        + basic_dtd.format(root="script:module", dtd="module")
        + '<script:module xmlns:script="http://openoffice.org/2000/script" '
        f'script:name="Module1" script:language="StarBasic">{escape(code)}</script:module>'
    )
    parts = {
        "Basic/script-lc.xml": libraries.encode(),
        "Basic/Standard/script-lb.xml": library.encode(),
        "Basic/Standard/Module1.xml": module.encode(),
    }
    manifest = "".join(
        f'<manifest:file-entry manifest:full-path="{name}" manifest:media-type="text/xml"/>'
        for name in parts
    )
    return _ods_bytes(_ods_content(1, scripts), manifest, parts)


def make_link_target_ods(value: int | float = 99) -> bytes:
    """An ods whose Sheet1.A1 holds `value` (the live value behind an external link)."""
    return _ods_bytes(_ods_content(value))


def make_linked_xlsx(cached: int | float = 42, target: str = "target.ods") -> bytes:
    """A workbook whose A1 is an external reference to `target`!Sheet1.A1 with a cached value."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006"
    head = '<?xml version="1.0" encoding="UTF-8"?>'
    ct = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    entries = {
        "[Content_Types].xml": (
            head + f'<Types xmlns="{pkg}/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{ct}.sheet.main+xml"/>'
            f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{ct}.worksheet+xml"/>'
            f'<Override PartName="/xl/externalLinks/externalLink1.xml" ContentType="{ct}.externalLink+xml"/>'
            "</Types>"
        ).encode(),
        "_rels/.rels": (
            head + f'<Relationships xmlns="{pkg}/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ).encode(),
        "xl/workbook.xml": (
            head + f'<workbook xmlns="{ns}" xmlns:r="{rel}">'
            '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>'
            '<externalReferences><externalReference r:id="rId2"/></externalReferences></workbook>'
        ).encode(),
        "xl/_rels/workbook.xml.rels": (
            head + f'<Relationships xmlns="{pkg}/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{rel}/externalLink" Target="externalLinks/externalLink1.xml"/>'
            "</Relationships>"
        ).encode(),
        "xl/worksheets/sheet1.xml": (
            head + f'<worksheet xmlns="{ns}"><sheetData><row r="1">'
            f"<c r=\"A1\"><f>[1]Sheet1!$A$1</f><v>{cached}</v></c></row></sheetData></worksheet>"
        ).encode(),
        "xl/externalLinks/externalLink1.xml": (
            head + f'<externalLink xmlns="{ns}" xmlns:r="{rel}"><externalBook r:id="rId1">'
            '<sheetNames><sheetName val="Sheet1"/></sheetNames>'
            '<sheetDataSet><sheetData sheetId="0"><row r="1">'
            f'<cell r="A1"><v>{cached}</v></cell></row></sheetData></sheetDataSet>'
            "</externalBook></externalLink>"
        ).encode(),
        "xl/externalLinks/_rels/externalLink1.xml.rels": (
            head + f'<Relationships xmlns="{pkg}/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/externalLinkPath" Target="{target}" TargetMode="External"/>'
            "</Relationships>"
        ).encode(),
    }
    return build_zip(entries)


def make_xlsx_formulas() -> bytes:
    """openpyxl workbook with formulas and no cached values (SUM, XLOOKUP, SUMPRODUCT, 1/0)."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    for i in range(1, 4):
        ws.cell(i, 1, i * 10)
        ws.cell(i, 2, f"k{i}")
        ws.cell(i, 3, i)
    ws["E1"] = "=SUM(A1:A3)"
    ws["E2"] = '=_xlfn.XLOOKUP("k2",B1:B3,A1:A3)'
    ws["E3"] = "=SUMPRODUCT(A1:A3,C1:C3)"
    ws["E4"] = "=1/0"
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def make_xlsx_links() -> bytes:
    """openpyxl workbook with an internal (#Sheet2!A1) and an external hyperlink."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    wb.create_sheet("Sheet2")
    ws["A1"] = "internal"
    ws["A1"].hyperlink = "#Sheet2!A1"
    ws["A2"] = "external"
    ws["A2"].hyperlink = "https://example.com/a"
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def make_odt_with_links() -> bytes:
    """An ODF text document with one external link and one link to a bookmark."""
    mime = "application/vnd.oasis.opendocument.text"
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.2">'
        f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        "</manifest:manifest>"
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" office:version="1.2">'
        "<office:body><office:text>"
        '<text:p><text:a xlink:type="simple" xlink:href="https://example.com/doc">external</text:a></text:p>'
        '<text:p><text:a xlink:type="simple" xlink:href="#target">internal</text:a></text:p>'
        '<text:p><text:bookmark text:name="target"/>the bookmark</text:p>'
        "</office:text></office:body></office:document-content>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", mime, compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/manifest.xml", manifest, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()
