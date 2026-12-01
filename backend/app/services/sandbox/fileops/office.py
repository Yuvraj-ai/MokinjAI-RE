"""Office file operations, part 1: shared helpers and `office_prepare`.

Standard library plus lazy openpyxl imports; relative imports only. The kernel
(uid 1000) validates and copies the input into a job directory before the
launcher (uid 10001) starts LibreOffice. Every refusal is returned as
`ok: false` text, never raised, and leaves no job directory behind.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import time
import uuid
import zipfile
from dataclasses import dataclass, field

from . import kinds, render
from .limits import OFFICE_INPUT_MAX_BYTES
from .validators import FileOpsError, is_encrypted, is_macro_enabled, zip_precheck

JOB_ID = re.compile(r"^[0-9a-f]{16}$")

OOXML_EXT = ("docx", "xlsx", "pptx")
CONVERT_PAIRS = {
    **{ext: "docx" for ext in ("doc", "dot", "odt", "ott", "rtf")},
    **{ext: "xlsx" for ext in ("xls", "xlt", "xlsb", "ods", "ots")},
    **{ext: "pptx" for ext in ("ppt", "pps", "pot", "odp", "otp")},
}
RECALC_EXT = ("xlsx", "ods")
RENDER_EXT = OOXML_EXT + tuple(CONVERT_PAIRS)

_MODES = ("recalculate", "convert", "render")
_LAUNCHER_MODE = {"recalculate": "recalculate", "convert": "convert", "render": "render_pdf"}
_NEEDS_PERSIST = "Document output is not enabled for this run, so this office tool cannot deliver a file."
_NO_IMAGES = "this model cannot see images; use read_file or execute_python to check the content"
_PAIRS_TEXT = (
    "writer files (doc, dot, odt, ott, rtf) to docx, spreadsheets (xls, xlt, xlsb, ods, ots) to xlsx "
    "and presentations (ppt, pps, pot, odp, otp) to pptx"
)
_RANGE = re.compile(r"^[A-Za-z]{1,3}[0-9]{1,7}(:[A-Za-z]{1,3}[0-9]{1,7})?$")
_VBA_MARKER = "_VBA_PROJECT".encode("utf-16-le")
_ODF_MIME = b"application/vnd.oasis.opendocument."

_ERROR_VALUE = re.compile(r"^(#(DIV/0!|NAME\?|REF!|VALUE!|N/A|NUM!|NULL!)|Err:5\d\d)$")
_LIST_CAP = 1000

# Part prefixes that LibreOffice may drop on a round trip, with the name to report.
_FEATURE_PREFIXES = (
    (("xl/slicers", "xl/slicerCaches"), "slicers"),
    (("xl/drawings",), "shapes or images"),
    (("xl/charts",), "charts"),
    (("xl/pivotTables",), "pivot tables"),
)


class _Refused(Exception):
    """A refusal sentence for the caller; never leaves the module."""


# -- helpers ----------------------------------------------------------------- #


def _is_odf_zip(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            if "mimetype" in names:
                with zf.open("mimetype") as fh:
                    if fh.read(64).startswith(_ODF_MIME):
                        return True
    except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError, RuntimeError):
        return False
    return False


def _odf_has_scripts(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return any(n.startswith(("Basic/", "Scripts/")) for n in zf.namelist())
    except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError, RuntimeError):
        return False


def office_macros(data: bytes) -> bool:
    """Macros by content: OOXML (project or content type), legacy OLE (VBA marker) or ODF scripts."""
    if data.startswith(b"PK\x03\x04"):
        if is_macro_enabled(data):
            return True
        return _odf_has_scripts(data)
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return _VBA_MARKER in data
    return False


def dropped_features(before: list[str], after: list[str]) -> list[str]:
    """Names of feature groups the original had parts for and the result lacks."""
    lost = []
    for prefixes, label in _FEATURE_PREFIXES:
        had = any(n.startswith(p) for n in before for p in prefixes)
        has = any(n.startswith(p) for n in after for p in prefixes)
        if had and not has:
            lost.append(label)
    return lost


@dataclass
class ScanReport:
    formula_cells: int = 0
    errors: list[tuple[str, str, str]] = field(default_factory=list)
    missing: list[tuple[str, str, str]] = field(default_factory=list)
    truncated: bool = False


def scan_workbook(real: str, *, max_cells: int = 500_000, budget_s: float = 8.0) -> ScanReport:
    """Count formulas and list error values and formulas with no cached value."""
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    report = ScanReport()
    deadline = time.monotonic() + budget_s
    formulas: dict[tuple[str, int, int], str] = {}
    scanned = 0
    wb = load_workbook(real, read_only=True, data_only=False)
    try:
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if getattr(cell, "data_type", None) is None:
                        continue
                    scanned += 1
                    if scanned > max_cells or (scanned % 1000 == 0 and time.monotonic() > deadline):
                        report.truncated = True
                        break
                    if cell.data_type == "f":
                        formulas[(ws.title, cell.row, cell.column)] = str(cell.value)
                if report.truncated:
                    break
            if report.truncated:
                break
    finally:
        wb.close()
    report.formula_cells = len(formulas)
    wb = load_workbook(real, read_only=True, data_only=True)
    seen = 0
    try:
        for ws in wb.worksheets:
            for r, row in enumerate(ws.iter_rows(min_row=1, min_col=1, values_only=True), start=1):
                for c, value in enumerate(row, start=1):
                    seen += 1
                    if seen % 1000 == 0 and time.monotonic() > deadline:
                        report.truncated = True
                        return report
                    key = (ws.title, r, c)
                    ref = f"{get_column_letter(c)}{r}"
                    if isinstance(value, str) and _ERROR_VALUE.match(value):
                        if len(report.errors) < _LIST_CAP:
                            report.errors.append((ws.title, ref, value))
                    elif value is None and key in formulas and len(report.missing) < _LIST_CAP:
                        report.missing.append((ws.title, ref, formulas[key]))
    finally:
        wb.close()
    return report


# -- office_prepare ----------------------------------------------------------- #


def _extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _check_mode(mode: str, ext: str, to: str | None) -> str:
    """Validate the extension for the mode; return the output extension."""
    if mode == "recalculate":
        if ext not in RECALC_EXT:
            raise _Refused("office_recalculate works on xlsx and ods files only")
        return ext
    if mode == "convert":
        if ext in OOXML_EXT:
            raise _Refused(f"the file is already {ext}; there is nothing to convert")
        wanted = CONVERT_PAIRS.get(ext)
        if wanted is None:
            raise _Refused(f"office_convert supports {_PAIRS_TEXT}; '.{ext}' is not supported")
        if to != wanted:
            raise _Refused(f"a .{ext} file converts to {wanted}, not {to!r}; office_convert supports {_PAIRS_TEXT}")
        return wanted
    if ext not in RENDER_EXT:
        raise _Refused(
            "office_render reads docx, xlsx, pptx, doc, xls, ppt, odt, ods and odp files; "
            f"'.{ext}' is not supported"
        )
    return "pdf"


def _check_content(path: str, ext: str, data: bytes) -> None:
    if is_encrypted(data):
        raise _Refused(f"'{path}' is encrypted (password-protected); LibreOffice was not started")
    kind = kinds.kind_of(data)
    if kind == "pdf":
        raise _Refused(f"'{path}' is a PDF, not an office document; read_file can read it")
    if kind in ("png", "jpeg", "webp", "gif"):
        raise _Refused(f"'{path}' is an image, not an office document")
    if kind == "text":
        if not (ext == "rtf" and data.lstrip().startswith(b"{\\rtf")):
            raise _Refused(f"'{path}' is a text file, not an office document; use read_file")
    elif kind == "binary":
        raise _Refused(f"'{path}' is not an office document LibreOffice can read")
    elif kind == "zip" and not (ext == "xlsb" or _is_odf_zip(data)):
        raise _Refused(f"'{path}' is a zip archive, not an office document")
    if data.startswith(b"PK\x03\x04"):
        try:
            zip_precheck(data)
        except FileOpsError as exc:
            raise _Refused(f"'{path}' failed the archive safety check ({exc.code}); it was not opened") from exc
    try:
        has_macros = office_macros(data)
    except FileOpsError as exc:
        raise _Refused(f"'{path}' is not a readable archive ({exc.code}); it was not opened") from exc
    if has_macros:
        raise _Refused(
            f"'{path}' contains macros; the office tools do not open macro-enabled files. "
            "Remove the macros first"
        )


def _trim_workbook(data: bytes, sheet: str | None, cell_range: str | None) -> bytes:
    """Hide every other sheet and set the print area, on the copy only."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data))
    names = wb.sheetnames
    target = sheet if sheet is not None else wb.active.title
    if target not in names:
        raise _Refused(f"the workbook has no sheet named {target!r}; its sheets are: {', '.join(names)}")
    for ws in wb.worksheets:
        ws.sheet_state = "visible" if ws.title == target else "hidden"
    wb.active = names.index(target)
    if cell_range is not None:
        wb[target].print_area = cell_range
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _write_copy(path: str, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        view = memoryview(data)
        while len(view):
            view = view[os.write(fd, view) :]
    finally:
        os.close(fd)
    os.chmod(path, 0o644)


def _make_job(office_dir: str, ext: str, payload: bytes) -> str:
    job = uuid.uuid4().hex[:16]
    root = os.path.join(office_dir, job)
    try:
        for sub, mode in ((root, 0o755), (os.path.join(root, "in"), 0o755), (os.path.join(root, "out"), 0o777)):
            os.mkdir(sub)
            os.chmod(sub, mode)
        _write_copy(os.path.join(root, "in", f"input.{ext}"), payload)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return job


def prepare(state, args: dict) -> dict:
    """Validate the request and the input, then make `<office>/<job>/{in,out}`."""
    mode = args.get("mode") if isinstance(args, dict) else None
    path = args.get("path") if isinstance(args, dict) else None
    if mode not in _MODES:
        return render.result(False, f"unknown office mode {mode!r}")
    if not isinstance(path, str):
        return render.result(False, "path must be a string")
    if mode == "render" and args.get("images") is False:
        return render.result(True, _NO_IMAGES)
    if mode != "render" and not state.persist_output:
        return render.result(False, _NEEDS_PERSIST)
    try:
        resolved = state.root.resolve(path)
        if not resolved.exists:
            return render.result(False, f"'{path}' was not found. Use list_files to see the available files.")
        if resolved.is_dir:
            return render.result(False, f"'{path}' is a folder, not a file. Use list_files to see what it holds.")
        ext = _extension(os.path.basename(resolved.real))
        target = _check_mode(mode, ext, args.get("to"))
        size = os.stat(resolved.real).st_size
        if size == 0:
            raise _Refused(f"'{path}' is empty")
        if size > OFFICE_INPUT_MAX_BYTES:
            raise _Refused(
                f"'{path}' is too large for the office tools ({size} bytes; the limit is {OFFICE_INPUT_MAX_BYTES})"
            )
        with open(resolved.real, "rb") as handle:
            data = handle.read()
        _check_content(path, ext, data)
        sheet, cell_range = args.get("sheet"), args.get("range")
        if sheet is not None or cell_range is not None:
            if mode != "render" or ext != "xlsx" or kinds.content_family(data) != "xlsx":
                raise _Refused("sheet and range apply to xlsx files in office_render only")
            if sheet is not None and not isinstance(sheet, str):
                raise _Refused("sheet must be a sheet name")
            if cell_range is not None and not (isinstance(cell_range, str) and _RANGE.match(cell_range)):
                raise _Refused("range must look like A1:C5")
            data = _trim_workbook(data, sheet, cell_range)
        job = _make_job(state.office_dir, ext, data)
    except _Refused as exc:
        return render.result(False, str(exc))
    except FileOpsError as exc:
        return render.result(False, str(exc))
    except ImportError:
        return render.result(False, "this sandbox image has no spreadsheet library for sheet and range")
    except OSError as exc:
        return render.result(False, f"could not prepare '{path}': {exc.strerror or exc}")
    except Exception as exc:  # noqa: BLE001 - a library failure is one sentence
        reason = (str(exc).splitlines() or [type(exc).__name__])[0][:200]
        return render.result(False, f"could not prepare '{path}': {reason}")
    out = render.result(True, f"prepared '{path}' for {mode}")
    out["office"] = {"job": job, "source": f"input.{ext}", "target": target, "mode": _LAUNCHER_MODE[mode]}
    return out
