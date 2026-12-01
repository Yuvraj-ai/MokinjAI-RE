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
