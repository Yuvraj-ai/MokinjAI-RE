"""Sandbox hardening against a real container (area a).

Marked `docker`: skipped unless the socket is reachable, the image is built and
MOKINJAY_SANDBOX_DOCKER=1 is set. Run:

    newgrp docker -c "cd backend && MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_sandbox_hardening_docker.py -q -m docker -s"

Every threshold is derived from the spec object under test, never a literal, so a changed
default cannot leave a stale number behind. The literals that remain are structural:
uid 61234 (an id nobody else uses), the tmpfs flag names and the `Seccomp: 2` mode.
"""

import contextlib
import dataclasses
import json
import os
import subprocess
import threading
import time
import uuid
from types import SimpleNamespace

import pytest

from app.services.sandbox import output_caps
from app.services.sandbox.backends import SandboxConfig
from app.services.sandbox.docker_backend import KERNEL_ENV, DockerBackend
from app.services.sandbox.protocol import JobRequest

pytestmark = pytest.mark.docker


@contextlib.contextmanager
def make_backend(tmp_path, *, spec_overrides=None, **config_overrides):
    spec = SandboxConfig(**config_overrides).container_spec(
        run_id=uuid.uuid4().hex[:8], host_root=str(tmp_path)
    )
    if spec_overrides:
        spec = dataclasses.replace(spec, **spec_overrides)
    (tmp_path / "data").mkdir(exist_ok=True)
    backend = DockerBackend(spec)
    backend.start()
    try:
        yield backend
    finally:
        backend.stop()


def spec_of(backend) -> "object":
    return backend._spec


def job(backend, code, timeout=30):
    """Run `code`, whose last output line is a JSON document; return it parsed."""
    response = backend.run(JobRequest(kind="python", code=code, timeout=timeout), timeout=timeout + 15)
    assert response.status == "ok", (response.status, response.stderr, response.error_message)
    lines = [line for line in response.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1])


def exec_in(backend, *argv) -> str:
    result = subprocess.run(
        ["docker", "exec", backend._container_id, *argv],
        capture_output=True, text=True, timeout=60,
    )
    return result.stdout + result.stderr


def status_field(text: str, name: str) -> str:
    for line in text.splitlines():
        if line.startswith(f"{name}:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError(f"{name} not found")


FORK_LOOP = """
import json, subprocess
children = []
try:
    while len(children) < 100000:
        children.append(subprocess.Popen(["sleep", "30"]))
except OSError as exc:
    error = exc.errno
else:
    error = None
count = len(children)
for child in children:
    child.kill()
print(json.dumps({"count": count, "errno": error}))
"""


# -- privileges ------------------------------------------------------------------- #


def test_capabilities_are_all_dropped(tmp_path):
    with make_backend(tmp_path) as backend:
        status = job(
            backend,
            "import json\ntext = open('/proc/self/status').read()\n"
            "print(json.dumps({l.split(':')[0]: l.split(':')[1].strip() for l in text.splitlines() if l.startswith('Cap')}))",
        )
    zero = "0" * 16
    assert status["CapEff"] == zero and status["CapBnd"] == zero and status["CapPrm"] == zero


def test_no_new_privs_and_seccomp_filter_are_on(tmp_path):
    with make_backend(tmp_path) as backend:
        result = job(
            backend,
            "import json\ntext = open('/proc/self/status').read()\n"
            "print(json.dumps({l.split(':')[0]: l.split(':')[1].strip() for l in text.splitlines()}))",
        )
    assert result["NoNewPrivs"] == "1"
    assert result["Seccomp"] == "2"


def test_docker_exec_inherits_the_hardening(tmp_path):
    with make_backend(tmp_path) as backend:
        spec = spec_of(backend)
        status = exec_in(backend, "cat", "/proc/self/status")
        limits = exec_in(backend, "cat", "/proc/self/limits")
    assert status_field(status, "CapEff") == "0" * 16
    assert status_field(status, "NoNewPrivs") == "1"
    rows = {" ".join(l.split()[:-3]): l.split()[-3:-1] for l in limits.splitlines()[1:]}
    assert rows["Max open files"] == [str(spec.ulimit_nofile)] * 2
    assert rows["Max processes"] == [str(spec.ulimit_nproc)] * 2


def test_default_seccomp_blocks_io_uring_informational(tmp_path):
    with make_backend(tmp_path) as backend:
        result = job(
            backend,
            "import ctypes, json\nlibc = ctypes.CDLL(None, use_errno=True)\n"
            "rc = libc.syscall(425, 1, 0)\nerr = ctypes.get_errno()\n"
            "seccomp = [l for l in open('/proc/self/status') if l.startswith('Seccomp:')][0].split()[1]\n"
            "print(json.dumps({'rc': rc, 'errno': err, 'seccomp': seccomp}))",
        )
    print(f"IO_URING_SETUP rc={result['rc']} errno={result['errno']} (informational)")
    assert result["seccomp"] == "2"


# -- limits ----------------------------------------------------------------------- #


def test_ulimits_match_the_spec(tmp_path):
    with make_backend(tmp_path) as backend:
        spec = spec_of(backend)
        got = job(
            backend,
            "import json, resource\n"
            "print(json.dumps([resource.getrlimit(r) for r in "
            "(resource.RLIMIT_NOFILE, resource.RLIMIT_FSIZE, resource.RLIMIT_NPROC)]))",
        )
    assert got == [
        [spec.ulimit_nofile] * 2,
        [spec.ulimit_fsize_bytes] * 2,
        [spec.ulimit_nproc] * 2,
    ]


def test_write_past_fsize_raises_efbig_and_the_kernel_survives(tmp_path):
    limit = 1024 * 1024
    with make_backend(tmp_path, ulimit_fsize_bytes=limit) as backend:
        result = job(
            backend,
            "import errno, json\n"
            "code = None\n"
            "try:\n"
            "    with open('/app/work/big.bin', 'wb') as f:\n"
            f"        for _ in range({2 * limit} // 65536):\n"
            "            f.write(b'x' * 65536)\n"
            "            f.flush()\n"
            "except OSError as exc:\n"
            "    code = exc.errno\n"
            "print(json.dumps({'efbig': code == errno.EFBIG}))",
        )
        assert result == {"efbig": True}
        alive = backend.run(JobRequest(kind="python", code="print('alive')", timeout=10), timeout=20)
        assert alive.stdout == "alive\n"


def test_fork_loop_stops_at_the_pids_limit_with_high_nproc(tmp_path):
    limit = 40
    with make_backend(tmp_path, pids_limit=limit, ulimit_nproc=1_000_000) as backend:
        result = job(backend, FORK_LOOP)
        assert 0 < result["count"] < limit
        assert result["errno"] is not None
        again = backend.run(JobRequest(kind="python", code="print('alive')", timeout=10), timeout=20)
        assert again.stdout == "alive\n"
        assert backend.is_alive()


def test_fork_loop_stops_at_a_low_nproc_with_high_pids_limit(tmp_path):
    nproc = 30
    probe = subprocess.run(["ps", "-u", "61234", "--no-headers"], capture_output=True, text=True)
    if probe.stdout.strip():
        pytest.skip("uid 61234 owns processes on this host; the nproc test needs an unused uid")
    spec = SandboxConfig(user="61234:61234", ulimit_nproc=nproc, pids_limit=256).container_spec(
        run_id=uuid.uuid4().hex[:8], host_root=str(tmp_path)
    )
    # `start()` is not used (the kernel socket is unreachable for another uid), so the
    # bind-mount directories it would create are made here, owned by the test user.
    os.makedirs(spec.host_ipc_dir)
    os.makedirs(spec.host_data_dir)
    backend = DockerBackend(spec)
    started = subprocess.run(backend._run_command(), capture_output=True, text=True, timeout=60)
    assert started.returncode == 0, started.stderr
    container = started.stdout.strip()
    try:
        loop = subprocess.run(
            ["docker", "exec", container, "python", "-c", FORK_LOOP],
            capture_output=True, text=True, timeout=60,
        )
        result = json.loads(loop.stdout.strip().splitlines()[-1])
    finally:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=60)
    assert 0 <= result["count"] < nproc < spec.pids_limit
    assert result["errno"] is not None


# -- tmpfs, shared memory, environment -------------------------------------------- #


def test_scripts_cannot_execute_from_tmpfs_mounts(tmp_path):
    with make_backend(tmp_path) as backend:
        result = job(
            backend,
            "import json, os, subprocess\nout = {}\n"
            "for path in ('/app/work/x.sh', '/app/output/x.sh', '/dev/shm/x.sh'):\n"
            "    with open(path, 'w') as f:\n        f.write('#!/bin/sh\\necho hi\\n')\n"
            "    os.chmod(path, 0o755)\n"
            "    try:\n        subprocess.run([path], check=False)\n        out[path] = 'ran'\n"
            "    except PermissionError:\n        out[path] = 'denied'\n"
            "print(json.dumps(out))",
        )
    assert result == {
        "/app/work/x.sh": "denied",
        "/app/output/x.sh": "denied",
        "/dev/shm/x.sh": "denied",
    }


def test_tmpfs_mounts_are_nosuid_nodev_noexec(tmp_path):
    with make_backend(tmp_path) as backend:
        spec = spec_of(backend)
        mounts = job(
            backend,
            "import json\nout = {}\n"
            "for line in open('/proc/mounts'):\n"
            "    parts = line.split()\n    out[parts[1]] = parts[3].split(',')\n"
            "print(json.dumps(out))",
        )
    for point in ("/app/work", "/app/output", "/dev/shm"):
        assert {"noexec", "nosuid", "nodev"} <= set(mounts[point]), point
    assert f"size={spec.shm_mb * 1024}k" in mounts["/dev/shm"]


def test_multiprocessing_pool_works(tmp_path):
    with make_backend(tmp_path) as backend:
        result = job(
            backend,
            "import json, multiprocessing\n"
            "with multiprocessing.get_context('fork').Pool(2) as pool:\n"
            "    print(json.dumps(pool.map(abs, [-1, -2])))",
        )
    assert result == [1, 2]


def test_office_tmpfs_mounts_when_configured(tmp_path):
    with make_backend(tmp_path, spec_overrides={"office_tmpfs_mb": 8}) as backend:
        result = job(
            backend,
            "import json\nout = {}\n"
            "for line in open('/proc/mounts'):\n"
            "    parts = line.split()\n    out[parts[1]] = parts[3].split(',')\n"
            "open('/app/office/probe.txt', 'w').write('ok')\n"
            "print(json.dumps(out.get('/app/office')))",
        )
    assert result is not None, "/app/office could not be mounted on the read-only root"
    assert {"noexec", "nosuid", "nodev", "size=8192k"} <= set(result)


def test_environment_is_the_allow_list(tmp_path):
    with make_backend(tmp_path) as backend:
        result = job(backend, "import json, os\nprint(json.dumps(dict(os.environ)))")
    assert result == dict(KERNEL_ENV)


# -- output caps, layer 2 ---------------------------------------------------------- #


def test_output_caps_layer_two_drops_extras_and_special_files(tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(output_caps, "logger", SimpleNamespace(warning=warnings.append))
    with make_backend(tmp_path, output_max_files=3, output_max_total_bytes=1024) as backend:
        job(
            backend,
            "import json, os, stat\nos.chdir('/app/output')\n"
            "for i in range(5):\n    open(f'f{i}', 'wb').write(bytes([65 + i]) * 100)\n"
            "open('big', 'wb').write(b'z' * 2048)\n"
            "os.symlink('/etc/passwd', 'link')\n"
            "os.link('f0', 'hl')\nos.mkfifo('pipe')\n"
            "try:\n    os.mknod('dev', 0o600 | stat.S_IFCHR, os.makedev(1, 3))\nexcept OSError:\n    pass\n"
            "print(json.dumps(True))",
        )
        collected = backend.collect_outputs()
    names = [name for name, _ in collected]
    assert len(names) == 3 and names == sorted(names)
    assert set(names) <= {"f0", "f1", "f2", "f3", "f4", "hl"}
    assert len({"f0", "hl"} & set(names)) <= 1
    contents = dict(collected)
    for name, data in contents.items():
        letter = "A" if name in ("f0", "hl") else chr(65 + int(name[1:]))
        assert data == letter.encode() * 100
    assert len(warnings) == 1


def test_collect_returns_regular_files_beside_a_fifo(tmp_path):
    with make_backend(tmp_path) as backend:
        job(
            backend,
            "import json, os\nos.mkfifo('/app/output/pipe')\n"
            "open('/app/output/real.txt', 'w').write('ok')\nprint(json.dumps(True))",
        )
        assert backend.collect_outputs() == [("real.txt", b"ok")]


# -- builder-verifies measurements -------------------------------------------------- #

SAMPLER = """
import json, os, threading, time
samples = {"pids": 0, "fds": 0}
stop = threading.Event()

def _read(path):
    try:
        return int(open(path).read().strip())
    except (OSError, ValueError):
        return 0

def _sample():
    while not stop.is_set():
        samples["pids"] = max(samples["pids"], _read("/sys/fs/cgroup/pids.current"))
        samples["fds"] = max(samples["fds"], len(os.listdir("/proc/self/fd")))
        time.sleep(0.01)

sampler = threading.Thread(target=_sample, daemon=True)
sampler.start()
"""

PANDAS_WORKLOAD = """
import multiprocessing
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd

frame = pd.DataFrame({"k": np.random.randint(0, 1000, 500_000), "v": np.random.rand(500_000)})
other = pd.DataFrame({"k": np.arange(1000), "w": np.random.rand(1000)})

def work(_):
    return frame.groupby("k")["v"].sum().shape[0] + frame.merge(other, on="k").shape[0]

with ThreadPoolExecutor(8) as pool:
    list(pool.map(work, range(8)))
with multiprocessing.get_context("fork").Pool(4) as pool:
    pool.map(abs, range(1000))
"""

FINISH = """
stop.set()
sampler.join()
peak_file = _read("/sys/fs/cgroup/pids.peak")
print(json.dumps({"pids": max(samples["pids"], peak_file), "fds": samples["fds"]}))
"""


def measure_pandas(tmp_path, **overrides):
    with make_backend(tmp_path, **overrides) as backend:
        spec = spec_of(backend)
        result = job(backend, SAMPLER + PANDAS_WORKLOAD + FINISH, timeout=90)
    return spec, result


def test_pandas_workload_stays_well_under_the_pids_limit(tmp_path):
    spec, result = measure_pandas(tmp_path)
    print(f"PIDS_PEAK={result['pids']} limit={spec.pids_limit}")
    assert 0 < result["pids"] < spec.pids_limit // 2


def test_nofile_peak_under_a_pandas_workload(tmp_path):
    spec, result = measure_pandas(tmp_path)
    print(f"NOFILE_PEAK={result['fds']} limit={spec.ulimit_nofile}")
    assert 0 < result["fds"] < spec.ulimit_nofile // 2


def test_shm_holds_a_multiprocessing_shared_array(tmp_path):
    with make_backend(tmp_path) as backend:
        mib = max(1, spec_of(backend).shm_mb // 2)
        result = job(
            backend,
            "import json, multiprocessing, os\nfrom multiprocessing import shared_memory\n"
            f"size = {mib} * 2**20\n"
            "shm = shared_memory.SharedMemory(create=True, size=size)\n"
            "for offset in range(0, size, 2**20):\n    shm.buf[offset:offset + 2**20] = b'\\x07' * 2**20\n"
            "def check():\n"
            "    other = shared_memory.SharedMemory(name=shm.name)\n"
            "    os._exit(0 if other.buf[size - 1] == 7 else 1)\n"
            "proc = multiprocessing.get_context('fork').Process(target=check)\nproc.start()\nproc.join()\n"
            "code = proc.exitcode\nshm.close()\nshm.unlink()\n"
            "print(json.dumps({'exit': code}))",
        )
    assert result == {"exit": 0}


def test_shm_limit_is_enforced_with_file_writes(tmp_path):
    with make_backend(tmp_path) as backend:
        spec = spec_of(backend)
        result = job(
            backend,
            "import errno, json, os\nwritten = 0\nerr = None\n"
            "with open('/dev/shm/fill.bin', 'wb') as f:\n"
            "    try:\n"
            "        while True:\n            f.write(b'\\0' * 2**20)\n            f.flush()\n            written += 1\n"
            "    except OSError as exc:\n        err = exc.errno\n"
            "os.unlink('/dev/shm/fill.bin')\n"
            "print(json.dumps({'mib': written, 'enospc': err == errno.ENOSPC}))",
        )
    print(f"SHM_WRITTEN_MIB={result['mib']} limit={spec.shm_mb}")
    assert result["enospc"] is True
    assert spec.shm_mb - 1 <= result["mib"] <= spec.shm_mb


def _uid_tasks(uid: int) -> int:
    listing = subprocess.run(
        ["ps", "-L", "-u", str(uid), "--no-headers"], capture_output=True, text=True, timeout=30
    )
    return len([line for line in listing.stdout.splitlines() if line.strip()])


def test_host_uid_task_count_delta_stays_far_below_nproc(tmp_path):
    config = SandboxConfig()
    uid = int(config.user.split(":")[0])
    baseline = _uid_tasks(uid)
    if baseline > config.ulimit_nproc - 4 * config.pids_limit:
        pytest.skip(
            f"uid {uid} already runs {baseline} tasks, too close to nproc "
            f"{config.ulimit_nproc}; raise SANDBOX_ULIMIT_NPROC"
        )
    peak = [baseline]
    done = threading.Event()

    def watch():
        while not done.is_set():
            peak[0] = max(peak[0], _uid_tasks(uid))
            time.sleep(0.5)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    failures = []

    def run_one(index):
        try:
            with make_backend(tmp_path / f"s{index}") as backend:
                job(
                    backend,
                    "import json, time\nfrom concurrent.futures import ThreadPoolExecutor\n"
                    "def burn(_):\n    end = time.time() + 5\n    while time.time() < end:\n        pass\n"
                    "with ThreadPoolExecutor(8) as pool:\n    list(pool.map(burn, range(8)))\n"
                    "print(json.dumps(True))",
                    timeout=60,
                )
        except BaseException as exc:  # noqa: BLE001 - reported below
            failures.append(exc)

    for index in range(4):
        (tmp_path / f"s{index}").mkdir()
    threads = [threading.Thread(target=run_one, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    done.set()
    watcher.join()
    assert not failures, failures
    print(f"HOST_UID_TASKS_BASELINE={baseline} HOST_UID_TASKS_MAX={peak[0]} nproc={config.ulimit_nproc}")
    assert peak[0] - baseline < 4 * config.pids_limit
    assert peak[0] < config.ulimit_nproc


def test_daemon_spec_round_trip_is_applied_by_docker(tmp_path):
    from app.services.sandbox.daemon import store
    from app.services.sandbox.instabox_backend import _spec_fields

    original = SandboxConfig(
        pids_limit=77, ulimit_nofile=555, ulimit_nproc=100_000, ulimit_fsize_bytes=2_000_000,
        shm_mb=17, output_max_files=7, output_max_total_bytes=7_000_000,
    ).container_spec(run_id=uuid.uuid4().hex[:8], host_root=str(tmp_path / "x"))
    original = dataclasses.replace(original, office_tmpfs_mb=9)
    fields = json.loads(json.dumps(_spec_fields(original)))
    rebuilt = store._container_spec("rt-" + uuid.uuid4().hex[:8], tmp_path, fields)
    for name in (
        "pids_limit", "ulimit_nofile", "ulimit_nproc", "ulimit_fsize_bytes", "shm_mb",
        "output_max_files", "output_max_total_bytes", "office_tmpfs_mb",
    ):
        assert getattr(rebuilt, name) == getattr(original, name), name

    (tmp_path / "data").mkdir(exist_ok=True)
    backend = DockerBackend(rebuilt)
    backend.start()
    try:
        inspected = json.loads(
            subprocess.run(
                ["docker", "inspect", backend._container_id],
                capture_output=True, text=True, timeout=60,
            ).stdout
        )[0]["HostConfig"]
    finally:
        backend.stop()
    assert inspected["PidsLimit"] == rebuilt.pids_limit
    assert inspected["CapDrop"] == ["ALL"]
    assert "no-new-privileges=true" in inspected["SecurityOpt"]
    ulimits = {u["Name"]: (u["Soft"], u["Hard"]) for u in inspected["Ulimits"]}
    assert ulimits == {
        "nofile": (rebuilt.ulimit_nofile,) * 2,
        "fsize": (rebuilt.ulimit_fsize_bytes,) * 2,
        "nproc": (rebuilt.ulimit_nproc,) * 2,
    }
    assert "/app/office" in inspected["Tmpfs"]
