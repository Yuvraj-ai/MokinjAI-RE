"""Launcher core: arguments, job directories, environment, registry, flow (area d, Task 8)."""

import ctypes
import os
import signal
import subprocess
import xml.etree.ElementTree as ET

import pytest

from app.services.sandbox import office as host
from unit_tests.office_helpers import load_launcher

lo = load_launcher()

JOB = "0123456789abcdef"


def good_argv(**over):
    values = {
        "job": JOB, "mode": "recalculate", "source": "input.xlsx",
        "target": "xlsx", "confinement": "off",
    }
    values.update(over)
    out = []
    for key, value in values.items():
        if value is not None:
            out += [f"--{key}", value]
    return out


class FakeProc:
    """A stand-in for `subprocess.Popen` that can create output, die or block."""

    def __init__(self, *, returncode=0, on_start=None, blocks=False, handler=None):
        self.returncode = None
        self._final = returncode
        self._on_start = on_start
        self.blocks = blocks
        self.terminated = False
        self.killed = False
        self._handler = handler
        self._calls = 0

    def start(self):
        if self._on_start:
            self._on_start()
        return self

    def wait(self, timeout=None):
        self._calls += 1
        if self.blocks and not self.killed:
            if self._calls == 1 and self._handler:
                self._handler()
            raise subprocess.TimeoutExpired("fake", timeout or 0)
        self.returncode = -9 if self.killed else self._final
        return self.returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class Rig:
    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / "office"
        self.root.mkdir()
        self.job_dir = self.root / JOB
        (self.job_dir / "in").mkdir(parents=True)
        (self.job_dir / "out").mkdir()
        (self.job_dir / "in" / "input.xlsx").write_bytes(b"x")
        self.spawns = []
        self.snapshot = {}
        self.proc_factory = lambda: FakeProc()
        monkeypatch.setattr(lo.signal, "signal", lambda *a: None)

    def spawn(self, argv, **kwargs):
        self.spawns.append((argv, kwargs))
        paths = lo.job_paths(JOB, root=str(self.root))
        reg = os.path.join(paths.profile, "user", "registrymodifications.xcu")
        self.snapshot = {
            "registry": os.path.exists(reg),
            "profile_mode": os.stat(paths.profile).st_mode & 0o777,
            "tmp_mode": os.stat(paths.tmp).st_mode & 0o777,
        }
        return self.proc_factory().start()

    def main(self, argv, **kw):
        kw.setdefault("confine", lambda mode, paths: None)
        return lo.main(
            argv, root=str(self.root), kernel_uid=os.getuid(), spawn=self.spawn, **kw
        )

    def left_over(self):
        return sorted(p.name for p in self.root.iterdir())


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return Rig(tmp_path, monkeypatch)


@pytest.mark.parametrize(
    "argv",
    [
        good_argv(mode="explode"),
        good_argv(mode="recalculate", target="docx"),
        good_argv(mode="render_pdf", target="xlsx"),
        good_argv(job="x"),
        good_argv(source="a/input.xlsx"),
        good_argv(source="../input.xlsx"),
        good_argv(confinement="maybe"),
        good_argv(target=None),
        good_argv(job=None),
        good_argv() + ["--extra", "1"],
        good_argv() + ["--job", JOB],
        [],
    ],
)
def test_main_rejects_bad_arguments(rig, argv):
    assert rig.main(argv) == 64
    assert rig.spawns == []
    assert rig.left_over() == [JOB]


def test_parity_with_the_host_module():
    for name in ("EXIT_USAGE", "EXIT_CONFINEMENT_UNAVAILABLE", "EXIT_UNSAFE_JOB", "EXIT_NO_OUTPUT"):
        assert getattr(lo, name) == getattr(host, name)
    assert lo.MODE_TARGETS == host.MODE_TARGETS
    assert lo.OFFICE_ROOT == host.OFFICE_ROOT


def test_job_paths_layout():
    p = lo.job_paths(JOB)
    assert p.root == f"/app/office/{JOB}"
    assert p.in_dir == f"/app/office/{JOB}/in"
    assert p.out_dir == f"/app/office/{JOB}/out"
    assert p.profile == f"/app/office/{JOB}.profile"
    assert p.tmp == f"/app/office/{JOB}.tmp"
    assert p.pipe == "/app/office/.lo-pipe"


def test_environment_is_exactly_the_allow_list(monkeypatch):
    monkeypatch.setenv("SECRET", "1")
    p = lo.job_paths(JOB)
    assert lo.make_environment(p) == {
        "HOME": p.profile,
        "TMPDIR": p.tmp,
        "SAL_USE_VCLPLUGIN": "svp",
        "LANG": "C.UTF-8",
        "PATH": "/usr/bin:/bin",
    }


def test_registry_xcu_is_wellformed_and_sets_the_names():
    xml = lo.registry_xcu()
    ET.fromstring(xml)
    root = ET.fromstring(xml)
    oor = "{http://openoffice.org/2001/registry}"
    rows = [
        (item.get(f"{oor}path"), prop.get(f"{oor}name"), prop.findtext("value"))
        for item in root
        for prop in item
    ]
    assert rows == [
        ("/org.openoffice.Office.Common/Security/Scripting", "MacroSecurityLevel", "3"),
        ("/org.openoffice.Office.Common/Security/Scripting", "DisableMacrosExecution", "true"),
        ("/org.openoffice.Office.Calc/Content/Update", "Link", "2"),
        ("/org.openoffice.Office.Calc/Formula/Load", "OOXMLRecalcMode", "0"),
        ("/org.openoffice.Office.Calc/Formula/Load", "ODFRecalcMode", "0"),
    ]


def test_soffice_argv_per_mode():
    p = lo.job_paths(JOB)
    common = [
        lo.SOFFICE, "--headless", "--norestore", "--nolockcheck", "--nodefault",
        "--nologo", "--nofirststartwizard", f"-env:UserInstallation=file://{p.profile}",
        "--convert-to",
    ]
    tail = ["--outdir", p.out_dir]
    assert lo.soffice_argv(p, "recalculate", "input.xlsx", "xlsx") == (
        common + ["xlsx:Calc MS Excel 2007 XML"] + tail + [f"{p.in_dir}/input.xlsx"]
    )
    assert lo.soffice_argv(p, "convert", "input.doc", "docx") == (
        common + ["docx:MS Word 2007 XML"] + tail + [f"{p.in_dir}/input.doc"]
    )
    assert lo.soffice_argv(p, "render_pdf", "input.pptx", "pdf") == (
        common + ["pdf"] + tail + [f"{p.in_dir}/input.pptx"]
    )
    assert lo.FILTERS["pptx"] == "pptx:Impress MS PowerPoint 2007 XML"
    assert lo.FILTERS["ods"] == "ods:calc8"


def test_check_job_dirs(tmp_path):
    def build(name):
        root = tmp_path / name
        (root / "in").mkdir(parents=True)
        (root / "out").mkdir()
        (root / "in" / "input.xlsx").write_bytes(b"x")
        return lo.JobPaths(str(root), str(root / "in"), str(root / "out"), "p", "t", "pipe")

    uid = os.getuid()
    lo.check_job_dirs(build("good"), "input.xlsx", kernel_uid=uid)

    p = build("in_link")
    os.rename(p.in_dir, p.in_dir + "_real")
    os.symlink(p.in_dir + "_real", p.in_dir)
    with pytest.raises(lo.UnsafeJob):
        lo.check_job_dirs(p, "input.xlsx", kernel_uid=uid)

    p = build("out_link")
    os.rmdir(p.out_dir)
    os.symlink(str(tmp_path), p.out_dir)
    with pytest.raises(lo.UnsafeJob):
        lo.check_job_dirs(p, "input.xlsx", kernel_uid=uid)

    with pytest.raises(lo.UnsafeJob):
        lo.check_job_dirs(build("foreign"), "input.xlsx", kernel_uid=uid + 1)

    # each owner check must fire on its own: only one path gets a foreign uid
    for label, foreign in (
        ("out_owner", lambda p: p.out_dir),
        ("file_owner", lambda p: p.in_dir + "/input.xlsx"),
    ):
        p = build(label)
        target = foreign(p)
        real = os.lstat

        def fake(path, _t=target, _real=real):
            st = _real(path)
            if str(path) == _t:
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink,
                                       uid + 1, st.st_gid, st.st_size,
                                       int(st.st_atime), int(st.st_mtime), int(st.st_ctime)))
            return st

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(os, "lstat", fake)
            with pytest.raises(lo.UnsafeJob):
                lo.check_job_dirs(p, "input.xlsx", kernel_uid=uid)

    p = build("input_link")
    os.remove(p.in_dir + "/input.xlsx")
    os.symlink("/etc/hostname", p.in_dir + "/input.xlsx")
    with pytest.raises(lo.UnsafeJob):
        lo.check_job_dirs(p, "input.xlsx", kernel_uid=uid)

    p = build("input_dir")
    os.remove(p.in_dir + "/input.xlsx")
    os.mkdir(p.in_dir + "/input.xlsx")
    with pytest.raises(lo.UnsafeJob):
        lo.check_job_dirs(p, "input.xlsx", kernel_uid=uid)


@pytest.mark.parametrize("suffix", ["profile", "tmp"])
@pytest.mark.parametrize("kind", ["dir", "file", "symlink"])
def test_main_refuses_an_existing_profile_or_tmp(rig, tmp_path, suffix, kind):
    target = rig.root / f"{JOB}.{suffix}"
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep").write_text("1")
    if kind == "dir":
        target.mkdir()
    elif kind == "file":
        target.write_text("x")
    else:
        os.symlink(victim, target)
    assert rig.main(good_argv()) == 79
    assert rig.spawns == []
    assert (victim / "keep").read_text() == "1"
    assert os.path.lexists(target)
    other = rig.root / f"{JOB}.{'tmp' if suffix == 'profile' else 'profile'}"
    assert not os.path.lexists(other)


def test_main_success_flow(rig, monkeypatch):
    umasks = []
    monkeypatch.setattr(os, "umask", lambda m: umasks.append(m) or 0o022)
    sentinel = object()
    rig.proc_factory = lambda: FakeProc(
        on_start=lambda: (rig.job_dir / "out" / "input.xlsx").write_bytes(b"ok")
    )
    confined = []

    def confine(mode, paths):
        confined.append((mode, paths.root))
        return sentinel

    assert rig.main(good_argv(confinement="enforce"), confine=confine) == 0
    assert umasks == [0]
    assert rig.snapshot == {"registry": True, "profile_mode": 0o700, "tmp_mode": 0o700}
    assert confined == [("enforce", str(rig.job_dir))]
    argv, kwargs = rig.spawns[0]
    paths = lo.job_paths(JOB, root=str(rig.root))
    assert argv == lo.soffice_argv(paths, "recalculate", "input.xlsx", "xlsx")
    assert kwargs["env"] == lo.make_environment(paths)
    assert kwargs["preexec_fn"] is sentinel
    assert rig.left_over() == [JOB]


def test_main_creates_the_pipe_dir_for_the_child_and_removes_it(rig):
    seen = {}

    def on_start():
        st = os.lstat(rig.root / ".lo-pipe")
        seen["mode"] = st.st_mode & 0o777
        seen["uid"] = st.st_uid
        (rig.root / ".lo-pipe" / "OSL_PIPE_x").write_text("")
        (rig.job_dir / "out" / "input.xlsx").write_bytes(b"ok")

    rig.proc_factory = lambda: FakeProc(on_start=on_start)
    assert rig.main(good_argv()) == 0
    assert seen == {"mode": 0o700, "uid": os.getuid()}
    assert rig.left_over() == [JOB]


def test_main_reuses_a_pipe_dir_it_owns(rig):
    """A launcher killed with SIGKILL leaves the directory; the next job must still run."""
    os.mkdir(rig.root / ".lo-pipe", 0o700)
    rig.proc_factory = lambda: FakeProc(
        on_start=lambda: (rig.job_dir / "out" / "input.xlsx").write_bytes(b"ok")
    )
    assert rig.main(good_argv()) == 0
    assert rig.left_over() == [JOB]


@pytest.mark.parametrize("kind", ["file", "symlink", "open_mode"])
def test_main_refuses_a_foreign_pipe_dir(rig, tmp_path, kind):
    target = rig.root / ".lo-pipe"
    victim = tmp_path / "victim"
    victim.mkdir()
    if kind == "file":
        target.write_text("x")
    elif kind == "symlink":
        os.symlink(victim, target)
    else:
        os.mkdir(target, 0o777)
        os.chmod(target, 0o777)
    assert rig.main(good_argv()) == 79
    assert rig.spawns == []
    assert os.path.lexists(target)
    assert victim.is_dir()
    assert rig.left_over() == [".lo-pipe", JOB]


def test_main_passes_through_exit_codes_and_flags_no_output(rig):
    rig.proc_factory = lambda: FakeProc(returncode=3)
    assert rig.main(good_argv()) == 3
    assert rig.left_over() == [JOB]
    rig.proc_factory = lambda: FakeProc(returncode=0)
    assert rig.main(good_argv()) == 80
    assert rig.left_over() == [JOB]


def test_main_sigterm_terminates_the_child_and_cleans_up(rig, monkeypatch):
    handlers = {}
    monkeypatch.setattr(lo.signal, "signal", lambda sig, h: handlers.setdefault(sig, h))
    monkeypatch.setattr(lo, "TERM_GRACE_SECONDS", 0)
    procs = []

    def factory():
        proc = FakeProc(
            blocks=True, handler=lambda: handlers[signal.SIGTERM](signal.SIGTERM, None)
        )
        procs.append(proc)
        return proc

    rig.proc_factory = factory
    assert rig.main(good_argv()) == 143
    assert procs[0].terminated and procs[0].killed
    assert rig.left_over() == [JOB]


@pytest.mark.parametrize("returncode,expected", [(-9, 137), (-11, 139)])
def test_main_maps_signal_death_to_128_plus_n(rig, returncode, expected):
    rig.proc_factory = lambda: FakeProc(returncode=returncode)
    assert rig.main(good_argv()) == expected
    assert rig.left_over() == [JOB]


def test_main_passes_a_child_exit_78_through(rig):
    rig.proc_factory = lambda: FakeProc(returncode=78)
    assert rig.main(good_argv(confinement="required")) == 78
    assert rig.left_over() == [JOB]


def test_sigterm_handler_is_installed_before_directories_are_made(rig, monkeypatch):
    order = []
    monkeypatch.setattr(lo.signal, "signal", lambda *a: order.append("signal"))
    real_mkdir = os.mkdir
    monkeypatch.setattr(os, "mkdir", lambda *a, **k: (order.append("mkdir"), real_mkdir(*a, **k))[1])
    rig.main(good_argv())
    assert order[0] == "signal"


# --- Task 9: seccomp deny-list -------------------------------------------------

import struct

X86 = "x86_64"
ARM = "aarch64"
ARCH = {X86: 0xC000003E, ARM: 0xC00000B7}
NRS = {
    X86: {"ptrace": 101, "vm_read": 310, "vm_write": 311, "socket": 41, "socketpair": 53, "seccomp": 317},
    ARM: {"ptrace": 117, "vm_read": 270, "vm_write": 271, "socket": 198, "socketpair": 199, "seccomp": 277},
}
ALLOW = 0x7FFF0000
KILL = 0x80000000
EPERM_VERDICT = 0x00050001
EAFNOSUPPORT_VERDICT = 0x00050000 | 97


def run_bpf(program, nr, arch, args0=0):
    """A minimal classic-BPF interpreter: LD abs, JEQ/JGE k, RET k."""
    data = struct.pack("<IIQQ", nr, arch, 0, args0)
    acc = 0
    pc = 0
    for _ in range(len(program) + 1):
        code, jt, jf, k = program[pc]
        if code == 0x20:
            acc = struct.unpack_from("<I", data, k)[0]
            pc += 1
        elif code == 0x15:
            pc += 1 + (jt if acc == k else jf)
        elif code == 0x35:
            pc += 1 + (jt if acc >= k else jf)
        elif code == 0x06:
            return k
        else:
            raise AssertionError(f"unsupported opcode {code:#x}")
    raise AssertionError("program did not return")


def test_first_instructions_check_the_architecture():
    program = lo.build_filter(X86)
    assert program[0] == (0x20, 0, 0, 4)
    assert program[1] == (0x15, 1, 0, 0xC000003E)
    assert program[2] == (0x06, 0, 0, 0x80000000)


def test_foreign_architecture_is_killed():
    assert run_bpf(lo.build_filter(X86), 0, ARCH[ARM]) == KILL
    assert run_bpf(lo.build_filter(ARM), 0, ARCH[X86]) == KILL


def test_x32_numbers_are_killed_on_x86_64():
    assert run_bpf(lo.build_filter(X86), 0x40000000 + 1, ARCH[X86]) == KILL


@pytest.mark.parametrize("machine", [X86, ARM])
def test_ptrace_and_process_vm_return_eperm(machine):
    program = lo.build_filter(machine)
    for name in ("ptrace", "vm_read", "vm_write"):
        assert run_bpf(program, NRS[machine][name], ARCH[machine]) == EPERM_VERDICT


@pytest.mark.parametrize("machine", [X86, ARM])
def test_socket_and_socketpair_allow_only_af_unix(machine):
    program = lo.build_filter(machine)
    for name in ("socket", "socketpair"):
        nr = NRS[machine][name]
        assert run_bpf(program, nr, ARCH[machine], args0=1) == ALLOW
        for family in (2, 10, 16):
            assert run_bpf(program, nr, ARCH[machine], args0=family) == EAFNOSUPPORT_VERDICT
        assert run_bpf(program, nr, ARCH[machine], args0=(1 << 32) | 2) == EAFNOSUPPORT_VERDICT
        assert run_bpf(program, nr, ARCH[machine], args0=(1 << 32) | 1) == ALLOW


@pytest.mark.parametrize("machine", [X86, ARM])
def test_other_syscalls_are_allowed(machine):
    program = lo.build_filter(machine)
    for nr in (0, 257 if machine == X86 else 56, 59 if machine == X86 else 221,
               444, NRS[machine]["seccomp"], 425):
        assert run_bpf(program, nr, ARCH[machine]) == ALLOW


@pytest.mark.parametrize("machine", [X86, ARM])
def test_every_jump_stays_inside_and_the_program_ends_in_ret(machine):
    program = lo.build_filter(machine)
    assert program[-1][0] == 0x06
    for index, (code, jt, jf, _k) in enumerate(program):
        if code in (0x15, 0x35):
            assert index + 1 + jt < len(program)
            assert index + 1 + jf < len(program)


def test_pack_filter_is_eight_bytes_per_instruction():
    program = lo.build_filter(X86)
    packed = lo.pack_filter(program)
    assert len(packed) == 8 * len(program)
    assert packed[:8] == struct.pack("<HBBI", 0x20, 0, 0, 4)


def test_unsupported_machine_raises():
    with pytest.raises(lo.UnsupportedMachine):
        lo.build_filter("riscv64")


class FakeLibc:
    def __init__(self, results=(0, 0)):
        self.calls = []
        self._results = list(results)

    def prctl(self, *args):
        self.calls.append(("prctl", args))
        return self._results.pop(0)

    def syscall(self, *args):
        self.calls.append(("syscall", args))
        return self._results.pop(0)


def test_install_seccomp_calls_prctl_then_seccomp():
    libc = FakeLibc()
    lo.install_seccomp(X86, libc=libc)
    assert libc.calls[0] == ("prctl", (38, 1, 0, 0, 0))
    name, args = libc.calls[1]
    assert name == "syscall"
    assert args[:3] == (317, 1, 0)
    # a pointer-sized argument: a plain int would be truncated to 32 bits by ctypes (EFAULT)
    assert isinstance(args[3], ctypes.c_void_p) and args[3].value


def test_install_seccomp_raises_oserror_on_failure():
    with pytest.raises(OSError):
        lo.install_seccomp(X86, libc=FakeLibc(results=(0, -1)))
    with pytest.raises(OSError):
        lo.install_seccomp(X86, libc=FakeLibc(results=(-1, 0)))


# ---- Task 10: Landlock, the confinement switch ------------------------------------------

import io  # noqa: E402
import struct  # noqa: E402

FS_EXECUTE, FS_WRITE_FILE, FS_READ_FILE, FS_READ_DIR = 1, 2, 4, 8


def test_handled_rights_grow_with_the_abi():
    assert lo.handled_fs(1) == 0x1FFF
    assert lo.handled_fs(2) == 0x3FFF
    assert lo.handled_fs(3) == 0x7FFF
    assert lo.handled_fs(5) == 0xFFFF
    assert lo.handled_net(3) == 0
    assert lo.handled_net(4) == 3


@pytest.mark.parametrize("abi,size", [(1, 8), (2, 8), (3, 8), (4, 16), (5, 16), (6, 24), (7, 24)])
def test_attr_size_follows_the_abi(abi, size):
    assert len(lo.attr_for(abi)) == size


class FakeLayer:
    """A fake libc covering prctl and the landlock and seccomp syscalls."""

    def __init__(self, *, abi=6, seccomp_ok=True, seccomp_nr=317):
        self.abi = abi
        self.seccomp_ok = seccomp_ok
        self.seccomp_nr = seccomp_nr
        self.calls = []
        self.rules = []  # (allowed_access, path)
        self.restricted = False
        self.attr = b""

    def prctl(self, *args):
        self.calls.append("prctl")
        return 0

    def syscall(self, nr, *args):
        if nr == 444:
            attr, size, flags = args
            if flags == 1:
                self.calls.append("landlock_abi")
                return self.abi if self.abi else -1
            self.calls.append("landlock_create")
            self.attr = ctypes.string_at(attr.value, size)
            return os.open(os.devnull, os.O_RDONLY)
        if nr == 445:
            self.calls.append("landlock_add_rule")
            _fd, kind, ptr, _flags = args
            assert kind == 1
            allowed, parent_fd = struct.unpack("<Qi", ctypes.string_at(ptr.value, 12))
            self.rules.append((allowed, os.readlink(f"/proc/self/fd/{parent_fd}")))
            return 0
        if nr == 446:
            self.calls.append("landlock_restrict")
            self.restricted = True
            return 0
        if nr == self.seccomp_nr:
            self.calls.append("seccomp")
            return 0 if self.seccomp_ok else -1
        raise AssertionError(f"unexpected syscall {nr}")


def test_rules_get_the_right_masks(tmp_path):
    for name in ("lib", "bin", "in", "out"):
        (tmp_path / name).mkdir()
    (tmp_path / "dev_null").write_text("")
    layer = FakeLayer(abi=6)
    warnings = lo.apply_landlock(
        [str(tmp_path / "lib"), str(tmp_path / "in"), str(tmp_path / "missing")],
        [str(tmp_path / "bin")],
        [str(tmp_path / "out")],
        [str(tmp_path / "dev_null")],
        libc=layer,
    )
    assert warnings == []
    rules = {os.path.basename(path): mask for mask, path in layer.rules}
    assert "missing" not in rules
    assert rules["lib"] == FS_READ_FILE | FS_READ_DIR
    assert rules["in"] == FS_READ_FILE | FS_READ_DIR
    assert rules["bin"] == FS_READ_FILE | FS_READ_DIR | FS_EXECUTE
    assert rules["out"] == lo.handled_fs(6)
    # a file cannot carry directory rights: only read and write remain
    assert rules["dev_null"] == FS_READ_FILE | FS_WRITE_FILE
    assert layer.restricted
    assert layer.calls.index("prctl") < layer.calls.index("landlock_restrict")


def test_rules_are_masked_by_the_kernel_abi(tmp_path):
    (tmp_path / "out").mkdir()
    layer = FakeLayer(abi=1)
    lo.apply_landlock([], [], [str(tmp_path / "out")], [], libc=layer)
    assert layer.rules[0][0] == lo.handled_fs(1)


def test_strict_paths_are_not_followed(tmp_path):
    target = tmp_path / "real"
    target.mkdir()
    (tmp_path / "link").symlink_to(target)
    layer = FakeLayer()
    lo.apply_landlock([], [], [str(tmp_path / "link")], [], libc=layer, strict_paths=[str(tmp_path / "link")])
    assert layer.rules == []  # refused: O_NOFOLLOW on a symlink
    layer = FakeLayer()
    lo.apply_landlock([], [], [str(tmp_path / "link")], [], libc=layer)
    assert len(layer.rules) == 1  # a system path may be a symlink (/lib -> usr/lib)


def make_paths(tmp_path):
    paths = lo.job_paths(JOB, root=str(tmp_path))
    for p in (paths.in_dir, paths.out_dir, paths.profile, paths.tmp, paths.pipe):
        os.makedirs(p, exist_ok=True)
    return paths


@pytest.mark.parametrize(
    "mode,abi,seccomp_ok,machine,expect",
    [
        ("off", 6, True, "x86_64", ("none", [])),
        ("enforce", 6, True, "x86_64", ("ok", [])),
        ("enforce", 3, True, "x86_64", ("ok", ["TCP"])),
        ("enforce", 0, True, "x86_64", ("ok", ["Landlock"])),
        ("enforce", 6, False, "x86_64", ("ok", ["seccomp"])),
        ("enforce", 6, True, "riscv64", ("ok", ["seccomp"])),
        ("required", 0, True, "x86_64", ("raises", "Landlock")),
        ("required", 6, False, "x86_64", ("raises", "seccomp")),
        ("required", 3, True, "x86_64", ("ok", ["TCP"])),
    ],
)
def test_switch_matrix(tmp_path, mode, abi, seccomp_ok, machine, expect):
    layer = FakeLayer(abi=abi, seccomp_ok=seccomp_ok)
    paths = make_paths(tmp_path)
    kind, detail = expect
    if kind == "raises":
        with pytest.raises(lo.ConfinementUnavailable) as err:
            lo.apply_confinement(mode, paths, libc=layer, machine=machine)
        assert detail in str(err.value)
        return
    warnings = lo.apply_confinement(mode, paths, libc=layer, machine=machine)
    if kind == "none":
        assert layer.calls == [] and warnings == []
        return
    assert len(warnings) == len(detail)
    for word, line in zip(detail, warnings):
        assert word in line and line.startswith("WARNING")
    if detail == ["seccomp"]:
        assert layer.restricted  # Landlock still applied when seccomp is not
    if detail == ["Landlock"]:
        assert not layer.restricted


def test_seccomp_is_installed_before_landlock(tmp_path):
    layer = FakeLayer()
    lo.apply_confinement("enforce", make_paths(tmp_path), libc=layer, machine="x86_64")
    assert layer.calls.index("seccomp") < layer.calls.index("landlock_restrict")


def test_job_directories_get_their_rules(tmp_path):
    layer = FakeLayer()
    paths = make_paths(tmp_path)
    lo.apply_confinement("enforce", paths, libc=layer, machine="x86_64")
    rules = {path: mask for mask, path in layer.rules}
    full = lo.handled_fs(6)
    assert rules[paths.out_dir] == full
    assert rules[paths.profile] == full
    assert rules[paths.tmp] == full
    assert rules[paths.pipe] == full
    assert rules[paths.in_dir] == FS_READ_FILE | FS_READ_DIR


FORBIDDEN = {
    "/", "/app", "/app/data", "/app/work", "/app/output", "/app/ipc", "/app/office",
    "/etc", "/sys", "/root", "/home", "/dev",
}


def test_path_lists_never_grant_the_data_or_work_directories():
    for entry in lo.READ_PATHS + lo.EXEC_PATHS + lo.DEVICE_PATHS:
        assert os.path.isabs(entry) and os.path.normpath(entry) == entry
        assert entry not in FORBIDDEN
        assert not entry.startswith("/app/")


def test_child_confinement_exits_78_when_unavailable(tmp_path):
    def apply(mode, paths):
        raise lo.ConfinementUnavailable("Landlock is not available")

    err, codes = io.StringIO(), []
    lo.child_confinement("required", make_paths(tmp_path), apply=apply, stderr=err, exit_fn=codes.append)()
    assert "Landlock" in err.getvalue()
    assert "office confinement unavailable" in err.getvalue()
    assert codes == [78]


def test_child_confinement_prints_warnings_and_continues(tmp_path):
    err, codes = io.StringIO(), []
    fn = lo.child_confinement(
        "enforce", make_paths(tmp_path),
        apply=lambda mode, paths: ["WARNING one", "WARNING two"], stderr=err, exit_fn=codes.append,
    )
    fn()
    assert err.getvalue().splitlines() == ["WARNING one", "WARNING two"]
    assert codes == []


def test_an_unexpected_error_under_required_exits_78(tmp_path):
    def apply(mode, paths):
        raise OSError(13, "boom")

    err, codes = io.StringIO(), []
    lo.child_confinement("required", make_paths(tmp_path), apply=apply, stderr=err, exit_fn=codes.append)()
    assert codes == [78] and "boom" in err.getvalue()


def test_launcher_process_is_not_confined(rig, monkeypatch):
    called = []
    rig.proc_factory = lambda: FakeProc(
        on_start=lambda: (rig.job_dir / "out" / "input.xlsx").write_bytes(b"ok")
    )
    monkeypatch.setattr(lo, "apply_confinement", lambda mode, paths, **kw: called.append(mode) or [])
    assert lo.main(
        good_argv(confinement="enforce"), root=str(rig.root), kernel_uid=os.getuid(), spawn=rig.spawn
    ) == 0
    assert called == []  # nothing ran in the launcher itself
    preexec = rig.spawns[0][1]["preexec_fn"]
    preexec()
    assert called == ["enforce"]


# --- Task 13a: strace path-list helper -----------------------------------------

from unit_tests.office_helpers import load_trace_paths


def test_parse_trace_keeps_successful_opens_and_execs():
    trace = load_trace_paths()
    text = "\n".join(
        [
            'openat(AT_FDCWD, "/usr/lib/x.so", O_RDONLY|O_CLOEXEC) = 3',
            '123 execve("/usr/bin/soffice", ["soffice"], 0x7ffd /* 5 vars */) = 0',
            '[pid 124] stat("/etc/hosts", {st_mode=S_IFREG|0644, ...}) = 0',
            'openat(AT_FDCWD, "/nope", O_RDONLY) = -1 ENOENT (No such file or directory)',
            'execve("/usr/bin/missing", ["x"], 0x7ffd) = -1 ENOENT (No such file or directory)',
            'openat(AT_FDCWD, "/dev/null", O_WRONLY|O_CLOEXEC) = 4',
            'openat(AT_FDCWD, "/dev/urandom", O_RDONLY|O_CLOEXEC) = 5',
            'openat(AT_FDCWD, "relative/file", O_RDONLY) = 6',
            "+++ exited with 0 +++",
        ]
    )
    result = trace.parse_trace(text)
    assert "/usr/lib/x.so" in result.opened
    assert "/etc/hosts" in result.opened
    assert "/nope" not in result.opened
    assert "relative/file" not in result.opened
    assert result.executed == {"/usr/bin/soffice"}
    assert result.written_devices == {"/dev/null"}


def test_parse_trace_ignores_paths_under_the_job_tree():
    trace = load_trace_paths()
    text = "\n".join(
        [
            'openat(AT_FDCWD, "/app/office/0123456789abcdef/in/a.xlsx", O_RDONLY) = 3',
            'openat(AT_FDCWD, "/app/office/0123456789abcdef.profile/user/x", O_RDWR) = 4',
            'openat(AT_FDCWD, "/app/work/f", O_RDONLY) = 5',
            'openat(AT_FDCWD, "/usr/lib/y.so", O_RDONLY) = 6',
        ]
    )
    assert trace.parse_trace(text).opened == {"/usr/lib/y.so"}


def test_reduce_collapses_bulk_trees_and_keeps_etc_files_exact():
    trace = load_trace_paths()
    paths = {f"/usr/lib/libreoffice/program/lib{i}.so" for i in range(8)}
    paths |= {f"/etc/file{i}" for i in range(8)}
    paths |= {"/usr/lib/one.so", "/usr/share/zoneinfo/UTC"}
    out = trace.reduce_paths(paths)
    assert "/usr/lib/libreoffice" in out
    assert not any(p.startswith("/usr/lib/libreoffice/") for p in out)
    assert all(f"/etc/file{i}" in out for i in range(8))
    assert "/etc" not in out
    assert "/usr/lib/one.so" in out
    assert "/usr/share/zoneinfo/UTC" in out


def test_reduce_output_is_sorted_unique():
    trace = load_trace_paths()
    out = trace.reduce_paths({"/etc/b", "/etc/a", "/etc/b", "/usr/lib/z.so"})
    assert out == sorted(set(out)) == ["/etc/a", "/etc/b", "/usr/lib/z.so"]
