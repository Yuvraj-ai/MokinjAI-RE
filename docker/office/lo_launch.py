"""LibreOffice launcher for the office sandbox image.

Runs as uid 10001 inside the container, started by the host through `docker exec`
(or by the Instabox daemon). It creates a private profile and temp directory for one
job, starts `soffice` once as a child, waits, and removes both directories. Standard
library only; written for this project.

    python /app/lo_launch.py --job <16 hex> --mode convert|recalculate|render_pdf
        --source input.<ext> --target xlsx|ods|docx|pptx|pdf
        --confinement off|enforce|required

The launcher process itself is never confined: it must stay able to remove its own
directories. The LibreOffice child confines itself between fork and exec (see
`child_confinement`).
"""

import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable
from xml.sax.saxutils import escape

OFFICE_ROOT = "/app/office"
SOFFICE = "/usr/bin/soffice"

EXIT_USAGE = 64
EXIT_CONFINEMENT_UNAVAILABLE = 78
EXIT_UNSAFE_JOB = 79
EXIT_NO_OUTPUT = 80
EXIT_TERMINATED = 143

KERNEL_UID = 1000
TERM_GRACE_SECONDS = 3.0
POLL_SECONDS = 0.2

FILTERS = {
    "xlsx": "xlsx:Calc MS Excel 2007 XML",
    "ods": "ods:calc8",
    "docx": "docx:MS Word 2007 XML",
    "pptx": "pptx:Impress MS PowerPoint 2007 XML",
    "pdf": "pdf",
}
MODE_TARGETS = {
    "recalculate": ("xlsx", "ods"),
    "convert": ("docx", "xlsx", "pptx"),
    "render_pdf": ("pdf",),
}
CONFINEMENTS = ("enforce", "required", "off")

_JOB_RE = re.compile(r"^[0-9a-f]{16}$")
_SOURCE_RE = re.compile(r"^input\.[a-z0-9]{2,5}$")
_OPTIONS = ("job", "mode", "source", "target", "confinement")


class UnsafeJob(Exception):
    """The job directory is not in the shape the kernel is meant to leave."""


@dataclass(frozen=True)
class JobPaths:
    root: str
    in_dir: str
    out_dir: str
    profile: str
    tmp: str


def job_paths(job: str, root: str = OFFICE_ROOT) -> JobPaths:
    base = f"{root}/{job}"
    return JobPaths(base, f"{base}/in", f"{base}/out", f"{base}.profile", f"{base}.tmp")


def _lstat_kind(path: str, want, what: str, uid: int | None = None) -> None:
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise UnsafeJob(f"{what} is missing: {exc.strerror}") from exc
    if not want(st.st_mode):
        raise UnsafeJob(f"{what} has the wrong type")
    if uid is not None and st.st_uid != uid:
        raise UnsafeJob(f"{what} is not owned by the kernel user")


def check_job_dirs(paths: JobPaths, source: str, kernel_uid: int = KERNEL_UID) -> None:
    """Refuse symlinks, foreign owners and a non-regular input (lstat, never follow)."""
    _lstat_kind(paths.root, stat.S_ISDIR, "job directory")
    _lstat_kind(paths.in_dir, stat.S_ISDIR, "input directory", kernel_uid)
    _lstat_kind(paths.out_dir, stat.S_ISDIR, "output directory", kernel_uid)
    _lstat_kind(os.path.join(paths.in_dir, source), stat.S_ISREG, "input file", kernel_uid)


def make_environment(paths: JobPaths) -> dict[str, str]:
    """Nothing is inherited from the caller."""
    return {
        "HOME": paths.profile,
        "TMPDIR": paths.tmp,
        "SAL_USE_VCLPLUGIN": "svp",
        "LANG": "C.UTF-8",
        "PATH": "/usr/bin:/bin",
    }


# (config path, property name, type, value). The key paths are checked against the
# installed 25.2 schema and pinned by behaviour tests in Task 12a.
REGISTRY_ITEMS: list[tuple[str, str, str, str]] = [
    ("/org.openoffice.Office.Common/Security/Scripting", "MacroSecurityLevel", "int", "3"),
    ("/org.openoffice.Office.Common/Security/Scripting", "DisableMacrosExecution", "boolean", "true"),
    ("/org.openoffice.Office.Calc/Content/Update", "Link", "int", "2"),
    ("/org.openoffice.Office.Calc/Formula/Load", "OOXMLRecalcMode", "int", "0"),
    ("/org.openoffice.Office.Calc/Formula/Load", "ODFRecalcMode", "int", "0"),
]


def registry_xcu() -> str:
    items = "".join(
        f'<item oor:path="{escape(path)}"><prop oor:name="{escape(name)}" oor:op="fuse">'
        f"<value>{escape(value)}</value></prop></item>"
        for path, name, _type, value in REGISTRY_ITEMS
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"{items}</oor:items>"
    )


def soffice_argv(paths: JobPaths, mode: str, source: str, target: str) -> list[str]:
    return [
        SOFFICE, "--headless", "--norestore", "--nolockcheck", "--nodefault",
        "--nologo", "--nofirststartwizard",
        f"-env:UserInstallation=file://{paths.profile}",
        "--convert-to", FILTERS[target],
        "--outdir", paths.out_dir,
        os.path.join(paths.in_dir, source),
    ]


def child_confinement(mode: str, paths: JobPaths) -> Callable[[], None] | None:
    """The `preexec_fn` that confines the LibreOffice child. Filled in by Task 10."""
    return None


def _parse(argv: list[str]) -> dict[str, str] | None:
    if len(argv) != 2 * len(_OPTIONS):
        return None
    values: dict[str, str] = {}
    for flag, value in zip(argv[0::2], argv[1::2]):
        if not flag.startswith("--") or flag[2:] not in _OPTIONS or flag[2:] in values:
            return None
        values[flag[2:]] = value
    if set(values) != set(_OPTIONS):
        return None
    if not _JOB_RE.match(values["job"]) or not _SOURCE_RE.match(values["source"]):
        return None
    if values["mode"] not in MODE_TARGETS:
        return None
    if values["target"] not in MODE_TARGETS[values["mode"]]:
        return None
    if values["confinement"] not in CONFINEMENTS:
        return None
    return values


def _remove(path: str) -> None:
    def report(_func, failed, exc_info):
        print(f"cleanup failed for {failed}: {exc_info[1]}", file=sys.stderr)

    shutil.rmtree(path, onerror=report)


def _has_output(out_dir: str) -> bool:
    try:
        with os.scandir(out_dir) as entries:
            return any(e.is_file(follow_symlinks=False) for e in entries)
    except OSError:
        return False


def _wait(proc, state: dict) -> int:
    """Wait for the child; after SIGTERM, give it the grace period, then kill it."""
    while True:
        try:
            return proc.wait(timeout=POLL_SECONDS)
        except subprocess.TimeoutExpired:
            term_at = state.get("term_at")
            if term_at is not None and time.monotonic() - term_at >= TERM_GRACE_SECONDS:
                proc.kill()


def main(
    argv: list[str],
    *,
    root: str = OFFICE_ROOT,
    kernel_uid: int = KERNEL_UID,
    spawn=subprocess.Popen,
    confine=child_confinement,
) -> int:
    args = _parse(argv)
    if args is None:
        print("usage: lo_launch.py --job J --mode M --source S --target T --confinement C",
              file=sys.stderr)
        return EXIT_USAGE
    paths = job_paths(args["job"], root)
    os.umask(0)
    state: dict = {}
    holder: dict = {}

    def on_term(_signum, _frame):
        state["term_at"] = time.monotonic()
        if "proc" in holder:
            holder["proc"].terminate()

    # installed before any directory exists, so a SIGTERM during setup still runs cleanup
    signal.signal(signal.SIGTERM, on_term)
    created: list[str] = []
    try:
        for path in (paths.profile, paths.tmp):
            try:
                os.mkdir(path, 0o700)
            except OSError as exc:
                print(f"cannot create {path}: {exc.strerror}", file=sys.stderr)
                return EXIT_UNSAFE_JOB
            created.append(path)
        try:
            check_job_dirs(paths, args["source"], kernel_uid)
        except UnsafeJob as exc:
            print(f"unsafe job directory: {exc}", file=sys.stderr)
            return EXIT_UNSAFE_JOB
        user_dir = os.path.join(paths.profile, "user")
        os.mkdir(user_dir, 0o700)
        with open(os.path.join(user_dir, "registrymodifications.xcu"), "w") as handle:
            handle.write(registry_xcu())

        proc = spawn(
            soffice_argv(paths, args["mode"], args["source"], args["target"]),
            env=make_environment(paths),
            cwd=paths.tmp,
            preexec_fn=confine(args["confinement"], paths),
        )
        holder["proc"] = proc
        if "term_at" in state:
            proc.terminate()
        code = _wait(proc, state)
        if "term_at" in state:
            return EXIT_TERMINATED
        if code < 0:
            return 128 + (-code)
        if code == 0 and not _has_output(paths.out_dir):
            return EXIT_NO_OUTPUT
        return code
    finally:
        for path in created:
            _remove(path)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
