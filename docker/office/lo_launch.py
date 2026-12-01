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

import ctypes
import os
import platform
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable
from xml.sax.saxutils import escape

OFFICE_ROOT = "/app/office"
# LibreOffice's OSL pipe ignores TMPDIR: it needs a writable /tmp or /var/tmp. The root
# is read-only, so the image points /var/tmp at this launcher-owned directory.
PIPE_DIR_NAME = ".lo-pipe"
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
    pipe: str


def job_paths(job: str, root: str = OFFICE_ROOT) -> JobPaths:
    base = f"{root}/{job}"
    return JobPaths(
        base, f"{base}/in", f"{base}/out", f"{base}.profile", f"{base}.tmp",
        f"{root}/{PIPE_DIR_NAME}",
    )


def ensure_pipe_dir(path: str) -> None:
    """Create the pipe directory (0700), or accept one this uid left behind.

    Shared by jobs (they never overlap: one session lock), so a launcher killed with
    SIGKILL must not block the next job. Anything else in its place is refused.
    """
    try:
        os.mkdir(path, 0o700)
        return
    except FileExistsError:
        pass
    except OSError as exc:
        raise UnsafeJob(f"cannot create the pipe directory: {exc.strerror}") from exc
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise UnsafeJob("the pipe directory is not the launcher's")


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


class UnsupportedMachine(Exception):
    """No syscall table for this CPU architecture, so no seccomp filter can be built."""


# seccomp_data layout: nr at 0, arch at 4, args[0] at 16 (low word first on both machines)
_SD_NR, _SD_ARCH, _SD_ARG0 = 0, 4, 16
_BPF_LD_ABS = 0x20
_BPF_JEQ_K = 0x15
_BPF_JGE_K = 0x35
_BPF_RET_K = 0x06
SECCOMP_ALLOW = 0x7FFF0000
SECCOMP_KILL = 0x80000000  # SECCOMP_RET_KILL_PROCESS
_X32_BIT = 0x40000000
_AF_UNIX = 1
_EPERM = 1
_EAFNOSUPPORT = 97


def _errno(code: int) -> int:
    return 0x00050000 | code


# machine -> (audit arch, ptrace, process_vm_readv, process_vm_writev, socket, socketpair, seccomp)
_MACHINES = {
    "x86_64": (0xC000003E, 101, 310, 311, 41, 53, 317),
    "aarch64": (0xC00000B7, 117, 270, 271, 198, 199, 277),
}


def build_filter(machine: str) -> list[tuple[int, int, int, int]]:
    """Classic BPF deny-list: block ptrace, process_vm_*, non-AF_UNIX sockets; allow the rest."""
    if machine not in _MACHINES:
        raise UnsupportedMachine(machine)
    arch, ptrace, vm_read, vm_write, sock, sockpair, _seccomp = _MACHINES[machine]
    program: list[tuple[int, int, int, int]] = [
        (_BPF_LD_ABS, 0, 0, _SD_ARCH),
        (_BPF_JEQ_K, 1, 0, arch),
        (_BPF_RET_K, 0, 0, SECCOMP_KILL),
        (_BPF_LD_ABS, 0, 0, _SD_NR),
    ]
    if machine == "x86_64":
        program += [(_BPF_JGE_K, 0, 1, _X32_BIT), (_BPF_RET_K, 0, 0, SECCOMP_KILL)]
    for nr in (ptrace, vm_read, vm_write):
        program += [(_BPF_JEQ_K, 0, 1, nr), (_BPF_RET_K, 0, 0, _errno(_EPERM))]
    program += [
        (_BPF_JEQ_K, 1, 0, sock),                       # socket: go check the family
        (_BPF_JEQ_K, 0, 4, sockpair),                   # not socketpair either: allow
        (_BPF_LD_ABS, 0, 0, _SD_ARG0),
        (_BPF_JEQ_K, 0, 1, _AF_UNIX),
        (_BPF_RET_K, 0, 0, SECCOMP_ALLOW),
        (_BPF_RET_K, 0, 0, _errno(_EAFNOSUPPORT)),
        (_BPF_RET_K, 0, 0, SECCOMP_ALLOW),
    ]
    return program


def pack_filter(instructions) -> bytes:
    return b"".join(struct.pack("<HBBI", *ins) for ins in instructions)


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]


def install_seccomp(machine: str | None = None, *, libc=None) -> None:
    """Set no_new_privs, then install the deny-list. Raises OSError when the kernel refuses."""
    machine = machine or platform.machine()
    program = build_filter(machine)
    libc = libc or ctypes.CDLL(None, use_errno=True)
    buffer = ctypes.create_string_buffer(pack_filter(program), 8 * len(program))
    fprog = _SockFprog(len(program), ctypes.addressof(buffer))
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")
    # SECCOMP_SET_MODE_FILTER = 1
    if libc.syscall(_MACHINES[machine][6], 1, 0, ctypes.c_void_p(ctypes.addressof(fprog))) != 0:
        raise OSError(ctypes.get_errno(), "seccomp(SECCOMP_SET_MODE_FILTER) failed")


class ConfinementUnavailable(Exception):
    """Confinement cannot be applied on this host (used by `required`, reported by `enforce`)."""


LANDLOCK_NR = (444, 445, 446)  # create_ruleset, add_rule, restrict_self
_LL_CREATE_VERSION = 1
_LL_RULE_PATH_BENEATH = 1

_FS_EXECUTE = 1 << 0
_FS_WRITE_FILE = 1 << 1
_FS_READ_FILE = 1 << 2
_FS_READ_DIR = 1 << 3
_FS_REFER = 1 << 13  # ABI 2
_FS_TRUNCATE = 1 << 14  # ABI 3
_FS_IOCTL_DEV = 1 << 15  # ABI 5
_NET_BIND_TCP = 1 << 0  # ABI 4
_NET_CONNECT_TCP = 1 << 1
# rights that may be attached to a file (not a directory) rule
_FILE_RIGHTS = _FS_EXECUTE | _FS_WRITE_FILE | _FS_READ_FILE | _FS_TRUNCATE | _FS_IOCTL_DEV

# From strace runs of Writer, Calc and Impress (render, recalculate, convert) on the
# office image (docker/office/trace_paths.py, reduced by hand: bulk trees as directories,
# /etc entries exact apart from /etc/fonts). Absolute, normalised, never under /app.
# /proc is granted whole: soffice.bin reads /proc/self/maps, /proc/version, /proc/filesystems
# and /proc/sys/vm/overcommit_memory, and /proc/self resolves per process.
READ_PATHS: list[str] = [
    "/etc/fonts",
    "/etc/group",
    "/etc/ld.so.cache",
    "/etc/libreoffice",
    "/etc/localtime",
    "/etc/nsswitch.conf",
    "/etc/passwd",
    "/etc/ssl/certs/ca-certificates.crt",
    "/proc",
    "/sys/devices/system/cpu/online",
    "/usr",
    "/var/cache/fontconfig",
]
# Execute rights: the soffice wrapper (an sh script) and what it runs, plus the dynamic
# loader the kernel opens for every binary.
EXEC_PATHS: list[str] = [
    "/usr/bin/basename",
    "/usr/bin/dash",
    "/usr/bin/dirname",
    "/usr/bin/grep",
    "/usr/bin/ls",
    "/usr/bin/sed",
    "/usr/bin/soffice",
    "/usr/bin/uname",
    "/usr/lib/libreoffice/program/oosplash",
    "/usr/lib/libreoffice/program/soffice",
    "/usr/lib/libreoffice/program/soffice.bin",
    "/usr/lib64/ld-linux-x86-64.so.2",
    "/usr/local/bin/python3",
]
DEVICE_PATHS: list[str] = ["/dev/null", "/dev/urandom"]


def handled_fs(abi: int) -> int:
    rights = (1 << 13) - 1  # the thirteen ABI 1 rights
    if abi >= 2:
        rights |= _FS_REFER
    if abi >= 3:
        rights |= _FS_TRUNCATE
    if abi >= 5:
        rights |= _FS_IOCTL_DEV
    return rights


def handled_net(abi: int) -> int:
    return (_NET_BIND_TCP | _NET_CONNECT_TCP) if abi >= 4 else 0


def attr_for(abi: int) -> bytes:
    """`struct landlock_ruleset_attr` sized for the kernel ABI (nothing scoped)."""
    fields = [handled_fs(abi)]
    if abi >= 4:
        fields.append(handled_net(abi))
    if abi >= 6:
        fields.append(0)
    return struct.pack(f"<{len(fields)}Q", *fields)


def _libc(libc):
    return libc or ctypes.CDLL(None, use_errno=True)


def landlock_abi(libc=None) -> int:
    """Highest Landlock ABI the kernel offers; 0 when Landlock is unavailable."""
    result = _libc(libc).syscall(LANDLOCK_NR[0], None, 0, _LL_CREATE_VERSION)
    return result if result > 0 else 0


def _add_rule(libc, ruleset_fd: int, path: str, access: int, nofollow: bool) -> str | None:
    flags = os.O_PATH | os.O_CLOEXEC | (os.O_NOFOLLOW if nofollow else 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"WARNING: Landlock rule skipped for {path}: {exc.strerror}"
    try:
        mode = os.fstat(fd).st_mode
        if nofollow and stat.S_ISLNK(mode):  # O_PATH|O_NOFOLLOW opens the link itself
            return f"WARNING: Landlock rule skipped for {path}: it is a symlink"
        if not stat.S_ISDIR(mode):
            access &= _FILE_RIGHTS
        rule = struct.pack("<Qi", access, fd)  # struct landlock_path_beneath_attr (packed)
        buffer = ctypes.create_string_buffer(rule, len(rule))
        result = libc.syscall(
            LANDLOCK_NR[1], ruleset_fd, _LL_RULE_PATH_BENEATH,
            ctypes.c_void_p(ctypes.addressof(buffer)), 0,
        )
        if result != 0:
            raise OSError(ctypes.get_errno(), f"landlock_add_rule failed for {path}")
    finally:
        os.close(fd)
    return None


def apply_landlock(read_paths, exec_paths, rw_paths, device_paths, *, libc=None, strict_paths=()) -> list[str]:
    """Restrict this process to the given paths. Returns warning lines.

    Raises `ConfinementUnavailable` when the kernel has no Landlock. Missing paths are skipped.
    `strict_paths` (the job's own directories) are opened with O_NOFOLLOW so a symlink put
    there cannot redirect a rule.
    """
    libc = _libc(libc)
    abi = landlock_abi(libc)
    if abi < 1:
        raise ConfinementUnavailable("Landlock is not available on this kernel")
    handled = handled_fs(abi)
    attr = attr_for(abi)
    buffer = ctypes.create_string_buffer(attr, len(attr))
    ruleset = libc.syscall(LANDLOCK_NR[0], ctypes.c_void_p(ctypes.addressof(buffer)), len(attr), 0)
    if ruleset < 0:
        raise OSError(ctypes.get_errno(), "landlock_create_ruleset failed")
    warnings: list[str] = []
    strict = set(strict_paths)
    read = _FS_READ_FILE | _FS_READ_DIR
    plan = (
        [(p, read) for p in read_paths]
        + [(p, read | _FS_EXECUTE) for p in exec_paths]
        + [(p, handled) for p in rw_paths]
        + [(p, _FS_READ_FILE | _FS_WRITE_FILE) for p in device_paths]
    )
    try:
        for path, access in plan:
            note = _add_rule(libc, ruleset, path, access & handled, path in strict)
            if note:
                warnings.append(note)
        if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")
        if libc.syscall(LANDLOCK_NR[2], ruleset, 0) != 0:
            raise OSError(ctypes.get_errno(), "landlock_restrict_self failed")
    finally:
        os.close(ruleset)
    if abi < 4:
        warnings.append(f"WARNING: Landlock ABI {abi} cannot deny TCP; the seccomp filter still blocks sockets")
    return warnings


def apply_confinement(mode: str, paths: JobPaths, *, libc=None, machine: str | None = None) -> list[str]:
    """Seccomp first, then Landlock. Runs in the LibreOffice child only. Returns warning lines.

    `off` does nothing. `enforce` applies what it can and warns about the rest. `required`
    raises `ConfinementUnavailable` when seccomp or Landlock cannot be applied.
    """
    if mode == "off":
        return []
    warnings: list[str] = []
    try:
        install_seccomp(machine, libc=libc)
    except (UnsupportedMachine, OSError) as exc:
        if mode == "required":
            raise ConfinementUnavailable(f"seccomp filter not installed: {exc}") from exc
        warnings.append(f"WARNING: seccomp filter not installed: {exc}")
    try:
        warnings += apply_landlock(
            READ_PATHS + [paths.in_dir], EXEC_PATHS,
            [paths.out_dir, paths.profile, paths.tmp, paths.pipe], DEVICE_PATHS,
            libc=libc,
            strict_paths=[paths.in_dir, paths.out_dir, paths.profile, paths.tmp, paths.pipe],
        )
    except (ConfinementUnavailable, OSError) as exc:
        if mode == "required":
            raise ConfinementUnavailable(f"Landlock not applied: {exc}") from exc
        warnings.append(f"WARNING: Landlock not applied: {exc}")
    return warnings


def child_confinement(
    mode: str, paths: JobPaths, *, apply=None, stderr=None, exit_fn=None
) -> Callable[[], None]:
    """The `preexec_fn` that confines the LibreOffice child between fork and exec."""

    def confine() -> None:
        out = stderr or sys.stderr
        stop = exit_fn or os._exit
        run = apply or apply_confinement
        try:
            warnings = run(mode, paths)
        except ConfinementUnavailable as exc:
            out.write(f"office confinement unavailable: {exc}\n")
            out.flush()
            stop(EXIT_CONFINEMENT_UNAVAILABLE)
            return
        except Exception as exc:  # never start an unconfined child under `required`
            out.write(f"office confinement failed: {exc}\n")
            out.flush()
            if mode == "required":
                stop(EXIT_CONFINEMENT_UNAVAILABLE)
            return
        for line in warnings:
            out.write(line + "\n")
        out.flush()

    return confine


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
            ensure_pipe_dir(paths.pipe)
            created.append(paths.pipe)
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
