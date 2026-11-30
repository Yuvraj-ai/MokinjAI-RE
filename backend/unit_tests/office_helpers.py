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
