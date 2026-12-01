"""The office launcher against the real office image (area d).

Marked `docker`: skipped unless MOKINJAY_SANDBOX_DOCKER=1 and the image is built
(`bash docker/office/build.sh 1`). Run:

    newgrp docker -c "cd backend && MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_office_launcher_docker.py -q -m docker"
"""

import json
import os
import subprocess

import pytest

from unit_tests.office_helpers import OFFICE_DIR

pytestmark = pytest.mark.docker

IMAGE = "mokinjay-sandbox-office:1"


def _docker_ready() -> bool:
    if os.environ.get("MOKINJAY_SANDBOX_DOCKER") != "1":
        return False
    try:
        probe = subprocess.run(
            ["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


if not _docker_ready():
    pytest.skip("office image or MOKINJAY_SANDBOX_DOCKER=1 missing", allow_module_level=True)


PROBE = r"""
import ctypes, json, os, sys
sys.path.insert(0, "/probe")
import lo_launch as lo

libc = ctypes.CDLL(None, use_errno=True)
out = {}
out["landlock_abi"] = lo.landlock_abi()
out["no_new_privs"] = libc.prctl(38, 1, 0, 0, 0)
try:
    lo.install_seccomp()
    out["seccomp_installed"] = True
except OSError as exc:
    out["seccomp_installed"] = False
    out["seccomp_error"] = str(exc)
libc.ptrace.restype = ctypes.c_long
out["ptrace_result"] = libc.ptrace(0, 0, 0, 0)
out["ptrace_errno"] = ctypes.get_errno()
ctypes.set_errno(0)
out["socket_result"] = libc.socket(2, 1, 0)
out["socket_errno"] = ctypes.get_errno()
ctypes.set_errno(0)
unix = libc.socket(1, 1, 0)
out["unix_socket_ok"] = unix >= 0

warnings = lo.apply_landlock(["/usr", "/lib", "/probe", "/proc"], [], [], [], libc=libc)
out["landlock_warnings"] = warnings
try:
    open("/etc/hostname").read()
    out["etc_read"] = "allowed"
except PermissionError:
    out["etc_read"] = "PermissionError"
import colorsys  # not loaded yet: python must still read its own library
out["import_after_landlock"] = colorsys.__name__
print(json.dumps(out))
"""


def test_default_seccomp_allows_the_confinement_syscalls():
    """Spec section 7 item 6: Docker's default seccomp profile lets the launcher confine itself."""
    result = subprocess.run(
        [
            "docker", "run", "--rm", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges=true",
            "--user", "10001:10001", "--read-only",
            "-v", f"{OFFICE_DIR}:/probe:ro",
            "--entrypoint", "python", IMAGE, "-c", PROBE,
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    got = json.loads(result.stdout.strip().splitlines()[-1])
    assert got["landlock_abi"] >= 1
    assert got["no_new_privs"] == 0
    assert got["seccomp_installed"] is True, got.get("seccomp_error")
    assert got["ptrace_result"] == -1 and got["ptrace_errno"] == 1  # EPERM
    assert got["socket_result"] == -1 and got["socket_errno"] == 97  # EAFNOSUPPORT
    assert got["unix_socket_ok"] is True
    assert got["etc_read"] == "PermissionError"
    assert got["import_after_landlock"] == "colorsys"


# -- Task 11: the launcher in the image, confinement off ----------------------- #

import time  # noqa: E402

from unit_tests.office_box import OfficeBox  # noqa: E402


@pytest.fixture(scope="module")
def box():
    with OfficeBox() as office_box:
        yield office_box


def test_office_mount_is_noexec_nosuid_nodev_and_sized(box):
    options = box.mountinfo("/app/office")
    for flag in ("noexec", "nosuid", "nodev", "size=131072k"):
        assert flag in options, options


def _timed(box, *args, **kwargs):
    start = time.monotonic()
    result = box.job(None, *args, **kwargs)
    print(f"job {args[0]} {args[2]}->{args[3]}: {time.monotonic() - start:.1f}s")
    return result


def test_writer_calc_impress_run_under_the_launcher_with_confinement_off(box):
    import io

    import openpyxl

    docx_bytes, xlsx_bytes, pptx_bytes = box.make_docx(), box.make_xlsx_formulas(), box.make_pptx()
    for data, ext in ((docx_bytes, "docx"), (xlsx_bytes, "xlsx"), (pptx_bytes, "pptx")):
        done = _timed(box, "render_pdf", data, ext, "pdf")
        assert done.outcome.exit_code == 0, done.outcome.stderr
        assert done.read_out("input.pdf").startswith(b"%PDF")
        box.cleanup(done.job)
    done = _timed(box, "recalculate", xlsx_bytes, "xlsx", "xlsx")
    assert done.outcome.exit_code == 0, done.outcome.stderr
    wb = openpyxl.load_workbook(io.BytesIO(done.read_out("input.xlsx")), data_only=True)
    assert wb["Data"]["D1"].value == 30
    assert wb["Data"]["D2"].value == 5500
    assert wb["Data"]["D3"].value == "#DIV/0!"
    box.cleanup(done.job)
    assert box.ls("/app/office") == []

    opener = {
        "docx": "import docx; docx.Document('{p}')",
        "xlsx": "import openpyxl; openpyxl.load_workbook('{p}')",
        "pptx": "import pptx; pptx.Presentation('{p}')",
    }
    legacy = {
        "doc": (box.legacy(docx_bytes, "docx", "doc"), "docx"),
        "xls": (box.legacy(xlsx_bytes, "xlsx", "xls"), "xlsx"),
        "ppt": (box.legacy(pptx_bytes, "pptx", "ppt"), "pptx"),
    }
    for ext, (data, target) in legacy.items():
        done = _timed(box, "convert", data, ext, target)
        assert done.outcome.exit_code == 0, done.outcome.stderr
        box.python(opener[target].format(p=f"/app/office/{done.job}/out/input.{target}"))
        # the launcher removed its profile and tmp directories
        assert box.ls("/app/office") == [done.job]
        box.cleanup(done.job)
    assert box.ls("/app/office") == []


# -- Task 12a: registry keys (macros off, link updates off) --------------------- #

import io  # noqa: E402
import re  # noqa: E402
import uuid  # noqa: E402

from unit_tests.office_helpers import (  # noqa: E402
    load_launcher, make_autorun_ods, make_link_target_ods, make_linked_xlsx,
)

lo = load_launcher()

# the same fixture with macros switched ON: proves the fixture really auto-runs
_MACROS_ON = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
    '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>0</value></prop></item>'
    '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
    '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>false</value></prop></item>'
    "</oor:items>"
)


def _exists(box, path: str) -> bool:
    return box.python(f"import os; print(os.path.exists({path!r}))").strip() == "True"


def test_registry_keys_exist_in_the_installed_schema(box):
    schema = box.python(
        "import glob\n"
        "print(''.join(open(f, encoding='utf8').read()"
        " for f in glob.glob('/usr/lib/libreoffice/share/registry/*.xcd')))"
    )
    for path, name, _type, _value in lo.REGISTRY_ITEMS:
        group = path.rsplit("/", 1)[1]
        pattern = (
            rf'oor:name="{re.escape(group)}"[^>]*>'
            rf'(?:(?!</node>).)*?<prop oor:name="{re.escape(name)}"'
        )
        assert re.search(pattern, schema, re.DOTALL), f"{name} not under {group}"


def _basic_engine_installed(box) -> bool:
    out = box.python(
        "import glob\n"
        "print(bool(glob.glob('/usr/lib/libreoffice/program/libsblo*')"
        " or glob.glob('/usr/lib/libreoffice/program/libbasprov*')))"
    )
    return out.strip() == "True"


def test_autorun_macro_fixture_fires_with_macros_enabled(box):
    """Positive control: without it the next test could pass because the fixture is broken.

    The office image installs no Basic engine (libreoffice-core/-calc/-writer/-impress only;
    the script providers are on the stop-rule list), so no macro can run at all. The control
    then has nothing to fire and the next test plus the registry keys are defence in depth.
    If a Basic engine is ever added, the fixture must really fire.
    """
    if not _basic_engine_installed(box):
        pytest.skip("the image has no Basic engine, so no macro can run and no control exists")
    marker = f"/app/office/marker-{uuid.uuid4().hex}"
    base = f"/app/office/control-{uuid.uuid4().hex[:8]}"
    try:
        box._exec(["sh", "-c", f"mkdir -m 0777 {base}"])
        box.put(f"{base}/auto.ods", make_autorun_ods(marker))
        box._exec(["chmod", "0644", f"{base}/auto.ods"])
        outcome = box.soffice_direct(
            ["--convert-to", "csv", "--outdir", base, f"{base}/auto.ods"], registry=_MACROS_ON
        )
        assert outcome.exit_code == 0, outcome.stderr
        assert _exists(box, marker), "the auto-run fixture did not fire even with macros enabled"
    finally:
        box._exec(["rm", "-rf", base, marker], user="10001:10001")
        box._exec(["rm", "-rf", base])


def test_the_image_has_no_basic_engine(box):
    """Why macros cannot run here (defence in depth with the registry keys)."""
    assert not _basic_engine_installed(box)


def test_autorun_macro_does_nothing_under_the_launcher(box):
    marker = f"/app/office/marker-{uuid.uuid4().hex}"
    done = box.job(None, "convert", make_autorun_ods(marker), "ods", "xlsx")
    assert done.outcome.exit_code == 0, done.outcome.stderr
    assert not _exists(box, marker)
    assert done.read_out("input.xlsx")[:2] == b"PK"
    box.cleanup(done.job)
    assert box.ls("/app/office") == []


def test_external_link_keeps_its_cached_value(box):
    """No positive control exists: even with link updates set to "always" and macro security
    off, headless LibreOffice 25.2 never refreshed this link (measured), so the key is
    defence in depth and this test pins the observable guarantee."""
    import openpyxl

    done = box.job(
        None, "recalculate", make_linked_xlsx(cached=42), "xlsx", "xlsx",
        extra_in={"target.ods": make_link_target_ods(99)},
    )
    assert done.outcome.exit_code == 0, done.outcome.stderr
    wb = openpyxl.load_workbook(io.BytesIO(done.read_out("input.xlsx")), data_only=True)
    assert wb.active["A1"].value == 42
    box.cleanup(done.job)


# -- Task 12b: recalculation with macros off, hyperlinks surviving --------------- #

from unit_tests.office_helpers import (  # noqa: E402
    load_launcher,
    make_odt_with_links,
    make_xlsx_formulas,
    make_xlsx_links,
)


def test_recalculate_fills_cached_values_with_macros_off(box):
    import openpyxl

    rows = {(path, name): value for path, name, _type, value in load_launcher().REGISTRY_ITEMS}
    scripting = "/org.openoffice.Office.Common/Security/Scripting"
    assert rows[(scripting, "MacroSecurityLevel")] == "3"  # the highest level
    assert rows[(scripting, "DisableMacrosExecution")] == "true"

    done = box.job(None, "recalculate", make_xlsx_formulas(), "xlsx", "xlsx")
    assert done.outcome.exit_code == 0, done.outcome.stderr
    sheet = openpyxl.load_workbook(io.BytesIO(done.read_out("input.xlsx")), data_only=True)["Data"]
    assert sheet["E1"].value == 60
    assert sheet["E2"].value == 20
    assert sheet["E3"].value == 140
    assert sheet["E4"].value == "#DIV/0!"
    box.cleanup(done.job)


def test_hyperlinks_survive_the_round_trip(box):
    import zipfile

    done = box.job(None, "recalculate", make_xlsx_links(), "xlsx", "xlsx")
    assert done.outcome.exit_code == 0, done.outcome.stderr
    with zipfile.ZipFile(io.BytesIO(done.read_out("input.xlsx"))) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        rels = archive.read("xl/worksheets/_rels/sheet1.xml.rels").decode()
    assert "https://example.com/a" in rels
    assert "Sheet2!A1" in sheet
    box.cleanup(done.job)

    done = box.job(None, "convert", make_odt_with_links(), "odt", "docx")
    assert done.outcome.exit_code == 0, done.outcome.stderr
    with zipfile.ZipFile(io.BytesIO(done.read_out("input.docx"))) as archive:
        rels = archive.read("word/_rels/document.xml.rels").decode()
        document = archive.read("word/document.xml").decode()
    assert "https://example.com/doc" in rels
    assert "<w:hyperlink" in document and "w:anchor=" in document
    box.cleanup(done.job)


# -- Task 13b: traced Landlock path lists, conversions under `required` ---------- #


def _required_matrix(box):
    """Run the Task 11 matrix under `required` confinement; yields (label, done, target)."""
    docx_bytes, xlsx_bytes, pptx_bytes = box.make_docx(), box.make_xlsx_formulas(), box.make_pptx()
    for label, data, ext in (("writer", docx_bytes, "docx"), ("calc", xlsx_bytes, "xlsx"),
                             ("impress", pptx_bytes, "pptx")):
        yield f"render {label}", box.job(None, "render_pdf", data, ext, "pdf", "required"), "pdf"
    yield "recalculate calc", box.job(None, "recalculate", xlsx_bytes, "xlsx", "xlsx", "required"), "xlsx"
    for ext, source, target in (("doc", docx_bytes, "docx"), ("xls", xlsx_bytes, "xlsx"),
                                ("ppt", pptx_bytes, "pptx")):
        legacy = box.legacy(source, target, ext)
        yield f"convert {ext}", box.job(None, "convert", legacy, ext, target, "required"), target


def test_three_apps_convert_under_required_confinement(box):
    import openpyxl

    for label, done, target in _required_matrix(box):
        assert done.outcome.exit_code == 0, f"{label}: {done.outcome.stderr}"
        if target == "pdf":
            assert done.read_out("input.pdf").startswith(b"%PDF"), label
        elif label.startswith("recalculate"):
            wb = openpyxl.load_workbook(io.BytesIO(done.read_out("input.xlsx")), data_only=True)
            assert wb["Data"]["D1"].value == 30
            assert wb["Data"]["D2"].value == 5500
            assert wb["Data"]["D3"].value == "#DIV/0!"
        box.cleanup(done.job)
    assert box.ls("/app/office") == []


def test_launcher_cleans_up_under_required_confinement(box):
    # the launcher process itself is unconfined, so it can remove <job>.profile and <job>.tmp
    for label, done, _target in _required_matrix(box):
        assert done.outcome.exit_code == 0, f"{label}: {done.outcome.stderr}"
        assert box.ls("/app/office") == [done.job], label
        box.cleanup(done.job)


# -- Task 13c: confinement probes ------------------------------------------------ #

CONFINED_PROBE = r"""
import ctypes, errno, json, os, sys
sys.path.insert(0, "/app")
import lo_launch as l

job = sys.argv[1]
paths = l.job_paths(job)
os.makedirs(paths.profile, mode=0o700, exist_ok=True)
os.makedirs(paths.tmp, mode=0o700, exist_ok=True)
l.ensure_pipe_dir(paths.pipe)
libc = ctypes.CDLL(None, use_errno=True)
libc.ptrace.restype = ctypes.c_long
out = {}


def attempt(fn):
    try:
        fn()
        return "ok"
    except PermissionError:
        return "PermissionError"
    except OSError as exc:
        return errno.errorcode.get(exc.errno, str(exc.errno))


def write(path):
    def run():
        with open(path, "w") as handle:
            handle.write("x")
    return run


def read(path):
    def run():
        with open(path, "rb") as handle:
            handle.read(1)
    return run


# before the confinement these work, so a denial afterwards is the confinement's doing
out["before_write_work"] = attempt(write("/app/work/before"))
out["before_read_kernel"] = attempt(read("/app/kernel.py"))
out["before_read_hostname"] = attempt(read("/etc/hostname"))
out["before_inet"] = libc.socket(2, 1, 0) >= 0

l.child_confinement("required", paths)()

ctypes.set_errno(0)
out["ptrace"] = [libc.ptrace(0, 0, 0, 0), ctypes.get_errno()]
ctypes.set_errno(0)
out["inet"] = [libc.socket(2, 1, 0), ctypes.get_errno()]
ctypes.set_errno(0)
out["netlink"] = [libc.socket(16, 3, 0), ctypes.get_errno()]
out["unix_ok"] = libc.socket(1, 1, 0) >= 0
out["read_kernel"] = attempt(read("/app/kernel.py"))
out["read_hostname"] = attempt(read("/etc/hostname"))
out["read_shadow"] = attempt(read("/etc/shadow"))
out["write_work"] = attempt(write("/app/work/after"))
out["write_in"] = attempt(write(paths.in_dir + "/probe.txt"))
out["write_other"] = attempt(write("/app/office/other-file"))
out["write_out"] = attempt(write(paths.out_dir + "/probe.txt"))
out["write_profile"] = attempt(write(paths.profile + "/probe.txt"))
print(json.dumps(out))
"""


@pytest.fixture(scope="module")
def confined_probe(box):
    job = "0123456789abcdef"
    box._exec(["sh", "-c", f"mkdir -m 0755 /app/office/{job} /app/office/{job}/in "
                           f"&& mkdir -m 0777 /app/office/{job}/out"])
    office_user = "10001:10001"
    try:
        raw = box._exec(["python", "-c", CONFINED_PROBE, job], user=office_user, timeout=120)
        assert raw.returncode == 0, raw.stderr.decode()
        yield json.loads(raw.stdout.decode().strip().splitlines()[-1])
    finally:
        box._exec(["rm", "-rf", f"/app/office/{job}.profile", f"/app/office/{job}.tmp",
                   "/app/office/.lo-pipe"], user=office_user)
        box.cleanup(job)


def test_confinement_blocks_ptrace_sockets_and_other_files(confined_probe):
    got = confined_probe
    # the probes mean something only if they would succeed without the confinement
    assert got["before_write_work"] == "ok", got
    assert got["before_read_kernel"] == "ok", got
    assert got["before_read_hostname"] == "ok", got
    assert got["before_inet"] is True, got
    assert got["ptrace"] == [-1, 1], got  # EPERM
    assert got["inet"] == [-1, 97], got  # EAFNOSUPPORT
    assert got["unix_ok"] is True, got
    assert got["read_kernel"] == "PermissionError", got
    assert got["read_shadow"] == "PermissionError", got
    assert got["read_hostname"] == "PermissionError", got
    assert got["write_work"] == "PermissionError", got
    assert got["write_in"] == "PermissionError", got
    assert got["write_other"] == "PermissionError", got
    assert got["write_out"] == "ok", got
    assert got["write_profile"] == "ok", got


def test_netlink_need_is_recorded(confined_probe):
    # Task 13b converted all three apps under `required` with AF_NETLINK denied (no
    # successful netlink call in any strace), so the deny-list keeps it denied.
    assert confined_probe["netlink"][0] == -1, confined_probe


# -- Task 13d: permission scheme and exec capabilities --------------------------- #

OFFICE_USER = "10001:10001"


def test_umask_zero_leaves_everything_deletable_by_uid_1000(box):
    done = box.job(None, "render_pdf", box.make_docx(), "docx", "pdf")
    assert done.outcome.exit_code == 0, done.outcome.stderr
    out = f"/app/office/{done.job}/out"
    # a subdirectory made by uid 10001 under umask 0, like soffice's own output tree
    box._exec(["sh", "-c", f"umask 0 && mkdir {out}/sub && touch {out}/sub/f"], user=OFFICE_USER)
    listing = box._exec(["find", out, "-printf", "%y %m\n"]).stdout.decode().split("\n")
    entries = [line.split() for line in listing if line]
    assert any(kind == "f" for kind, _ in entries)
    for kind, mode in entries:
        assert mode == ("666" if kind == "f" else "777"), entries
    removed = box._exec(["rm", "-rf", f"/app/office/{done.job}"])
    assert removed.returncode == 0, removed.stderr
    assert done.job not in box.ls("/app/office")


def _count_soffice(box) -> int:
    code = (
        "import os\n"
        "n = 0\n"
        "for d in os.listdir('/proc'):\n"
        "    if d.isdigit():\n"
        "        try:\n"
        "            c = open(f'/proc/{d}/cmdline', 'rb').read()\n"
        "        except OSError:\n"
        "            continue\n"
        "        if b'soffice' in c and b'python' not in c:\n"
        "            n += 1\n"
        "print(n)"
    )
    return int(box.python(code).strip())


def test_pre_created_profile_symlink_is_refused(box):
    for suffix, make in (("profile", "ln -s /app/work {p}"), ("tmp", "mkdir {p}")):
        job = {"profile": "a1" * 8, "tmp": "b2" * 8}[suffix]
        before = box.ls("/app/work")
        path = f"/app/office/{job}.{suffix}"
        made = box._exec(["sh", "-c", make.format(p=path)])
        assert made.returncode == 0, made.stderr
        done = box.job(job, "render_pdf", box.make_docx(), "docx", "pdf")
        assert done.outcome.exit_code == 79, (suffix, done.outcome.stderr)
        assert box.ls("/app/work") == before
        assert _count_soffice(box) == 0
        box._exec(["rm", "-rf", path, f"/app/office/{job}"])
        assert not [n for n in box.ls("/app/office") if n.startswith(job)]


def test_uid_1000_cannot_touch_launcher_owned_paths(box):
    target = "/app/office/x.profile"
    made = box._exec(["sh", "-c", f"mkdir -m 700 {target} && echo hi > {target}/f"],
                     user=OFFICE_USER)
    assert made.returncode == 0, made.stderr
    try:
        for command in (
            ["mv", target, "/app/office/y.profile"],
            ["rm", "-r", target],
            ["rmdir", target],
            ["touch", f"{target}/g"],
            ["ln", "-sf", "/app/work", target],
        ):
            assert box._exec(command).returncode != 0, command
        assert box._exec(["cat", f"{target}/f"], user=OFFICE_USER).stdout == b"hi\n"
    finally:
        box._exec(["rm", "-rf", target], user=OFFICE_USER)


def test_exec_as_runs_with_no_capabilities_and_no_new_privs(box):
    outcome = box.backend.exec_as(
        10001, ["/bin/sh", "-c", "id -u; grep -E 'CapEff|NoNewPrivs' /proc/self/status"], 10
    )
    assert outcome.exit_code == 0, outcome.stderr
    text = outcome.stdout.decode()
    assert text.split("\n")[0] == "10001"
    assert "CapEff:\t0000000000000000" in text
    assert "NoNewPrivs:\t1" in text


REMOTE_IMAGE_DOCX = r"""
import docx, zipfile
d = docx.Document(); d.add_paragraph('remote image')
raw = io.BytesIO(); d.save(raw)
src = zipfile.ZipFile(io.BytesIO(raw.getvalue()))
REL = ('<Relationship Id="rIdRemote" '
       'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
       'Target="http://10.255.255.1/x.png" TargetMode="External"/></Relationships>')
DRAW = ('<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
        '<wp:extent cx="914400" cy="914400"/><wp:docPr id="9" name="remote"/>'
        '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:nvPicPr><pic:cNvPr id="9" name="remote"/><pic:cNvPicPr/></pic:nvPicPr>'
        '<pic:blipFill><a:blip xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:link="rIdRemote"/>'
        '<a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
_buf = io.BytesIO()
with zipfile.ZipFile(_buf, 'w', zipfile.ZIP_DEFLATED) as dst:
    for item in src.infolist():
        data = src.read(item.filename)
        if item.filename == 'word/_rels/document.xml.rels':
            data = data.replace(b'</Relationships>', REL.encode())
        if item.filename == 'word/document.xml':
            i = data.rfind(b'<w:sectPr')
            data = data[:i] + DRAW.encode() + data[i:]
        dst.writestr(item, data)
"""


def test_remote_image_reference_does_not_stall(box):
    import zipfile

    source = box._python_bytes(REMOTE_IMAGE_DOCX)
    assert b"10.255.255.1" in zipfile.ZipFile(io.BytesIO(source)).read(
        "word/_rels/document.xml.rels")
    start = time.monotonic()
    done = box.job(None, "render_pdf", source, "docx", "pdf", "required")
    elapsed = time.monotonic() - start
    assert done.outcome.exit_code == 0, done.outcome.stderr
    assert done.read_out("input.pdf").startswith(b"%PDF")
    assert elapsed < 30, elapsed
    box.cleanup(done.job)
