"""Where the kernel runs, and what it can touch.

`IsolationBackend` is the seam ADR-010 needs: the session above it is identical
whether the kernel is inside a container or a plain process, so the Docker backend is
one implementation of an interface rather than the interface itself.

A `Protocol` rather than an ABC, deliberately. The tests need to stand in a fake
backend — to assert lazy start, ordering and teardown without a container — and
structural typing lets a small object do that without inheriting anything. The two
real backends also share no code worth inheriting: one builds a `docker run` command,
the other a `Popen`.
"""

import os
import stat
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, ClassVar, Protocol, runtime_checkable

from app.config import get_settings
from app.logging import logger
from app.services.sandbox.errors import ErrorKind, SandboxError
from app.services.sandbox.protocol import JobRequest, KernelResponse, send_request

# The kernel is one file, and the subprocess backend runs exactly the file that the
# image bakes in, so there is a single source of truth for what executes code.
KERNEL_PATH = Path(__file__).with_name("kernel.py")

# Upload ceiling, which is also the largest file a tier can be sized for. The upload
# route refuses above it; this is the second gate.
MAX_FILE_BYTES = 95 * 2**20

# (largest attached file, memory, cpus, tmpfs MB for /app/work and /app/output). A file
# at or above a threshold gets that tier, so 95 MiB — the upload ceiling — gets 2 GB.
# 256 MB is the tool-only size: the standard library and a small CSV, not pandas.
TIERS = (
    (0, "256m", "0.5", 64),
    (10 * 2**20, "512m", "0.5", 128),
    (50 * 2**20, "1g", "1.0", 256),
    (MAX_FILE_BYTES, "2g", "1.0", 512),
)

# The spec fields that must be positive integers (all but `office_tmpfs_mb`).
HARDENING_LIMITS = (
    "pids_limit",
    "ulimit_nofile",
    "ulimit_nproc",
    "ulimit_fsize_bytes",
    "shm_mb",
    "output_max_files",
    "output_max_total_bytes",
)


@dataclass(frozen=True)
class ContainerSpec:
    """The isolation contract: everything both backends are asked to honour.

    The Docker backend turns these into `run` flags. The subprocess backend honours
    what a plain process can — a time limit, a throwaway working directory — and
    cannot honour what it cannot: there is no network namespace to remove and no
    read-only root to impose. That asymmetry is stated at the top of the fallback's
    docstring rather than hidden.
    """

    name: str
    image: str
    memory: str
    cpus: str
    user: str
    network: str
    read_only: bool
    host_root: str
    output_tmpfs_mb: int
    work_tmpfs_mb: int
    max_run_seconds: int
    # Pinned to `memory` by `container_spec`: swap would let the container exceed the
    # limit this tier is meant to guarantee.
    memory_swap: str = ""
    socket_name: str = "kernel.sock"
    labels: dict[str, str] = field(default_factory=dict)
    # Hardening limits. Defaults equal the settings defaults so every existing
    # construction keeps working; `office_tmpfs_mb` 0 means no /app/office mount.
    pids_limit: int = 256
    ulimit_nofile: int = 1024
    ulimit_nproc: int = 4096
    ulimit_fsize_bytes: int = 99_614_720
    shm_mb: int = 64
    output_max_files: int = 50
    output_max_total_bytes: int = 209_715_200
    office_tmpfs_mb: int = 0
    # Persist mode (file tools): /app/output lasts for the whole run. The session sets it.
    persist_output: bool = False

    def __post_init__(self) -> None:
        for name in HARDENING_LIMITS:
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be at least 1")
        if self.office_tmpfs_mb < 0:
            raise ValueError("office_tmpfs_mb must not be negative")

    @property
    def output_caps(self):
        from app.services.sandbox.output_caps import OutputCaps

        return OutputCaps(self.output_max_files, self.output_max_total_bytes)

    @property
    def host_ipc_dir(self) -> str:
        return os.path.join(self.host_root, "ipc")

    @property
    def host_data_dir(self) -> str:
        return os.path.join(self.host_root, "data")

    @property
    def host_work_dir(self) -> str:
        return os.path.join(self.host_root, "work")

    @property
    def host_output_dir(self) -> str:
        return os.path.join(self.host_root, "output")

    @property
    def host_socket_path(self) -> str:
        return os.path.join(self.host_ipc_dir, self.socket_name)


def persist_kernel_flags(spec: ContainerSpec) -> list[str]:
    """Kernel arguments for persist mode; empty otherwise, so a run without file
    features starts the kernel with exactly the legacy command."""
    if not spec.persist_output:
        return []
    return [
        "--max-output-files", str(spec.output_max_files),
        "--max-output-bytes", str(spec.output_max_total_bytes),
        "--persist-output",
    ]


# What the host says when a kernel predates persist mode and rejects the flags.
REBUILD_MESSAGE = (
    "The sandbox image does not support persistent output; "
    "rebuild mokinjay-sandbox and update the sandbox daemon."
)


def kernel_rejected_flags(log: str) -> bool:
    return "unrecognized arguments" in log


@dataclass(frozen=True)
class ExecOutcome:
    """The result of one `exec_as` call: the raw exit status and the captured streams.

    Not a `KernelResponse`: an `exec_as` command is not a kernel job, so there is no
    JSON protocol to decode, only an exit code the host classifies.
    """

    exit_code: int
    stdout: bytes
    stderr: bytes
    timed_out: bool


@dataclass(frozen=True)
class SandboxConfig:
    """The sandbox's limits, resolved once from `Settings`.

    A dataclass rather than raw settings so a test can state a limit — a half-second
    timeout, say — without mutating the process-wide settings object.
    """

    backend: str = "auto"
    image: str = "mokinjay-sandbox:1"
    docker_bin: str = "docker"
    memory: str = "256m"
    cpus: str = "0.5"
    user: str = "1000:1000"
    network: str = "none"
    read_only: bool = True
    output_tmpfs_mb: int = 64
    work_tmpfs_mb: int = 64
    timeout_seconds: float = 30.0
    kernel_grace_seconds: float = 10.0
    max_run_seconds: int = 1800
    daemon_url: str = ""
    daemon_token: str = ""
    daemon_secret: str = ""
    daemon_timeout_grace: float = 30.0
    pids_limit: int = 256
    ulimit_nofile: int = 1024
    ulimit_nproc: int = 4096
    ulimit_fsize_bytes: int = 99_614_720
    shm_mb: int = 64
    output_max_files: int = 50
    output_max_total_bytes: int = 209_715_200
    office_tmpfs_mb: int = 0
    output_tmpfs_margin_mb: int = 16
    # Office image settings. `office_tmpfs_mb` (above) is the mount actually applied
    # (0 = none); `office_tmpfs_size_mb` is the configured size `with_office_image` applies.
    office_image: str = "mokinjay-sandbox-office:1"
    office_tmpfs_size_mb: int = 128
    office_confinement: str = "enforce"
    office_timeout_seconds: float = 60.0

    @classmethod
    def from_settings(cls, settings=None) -> "SandboxConfig":
        settings = settings or get_settings()
        return cls(
            backend=settings.SANDBOX_BACKEND,
            image=settings.SANDBOX_IMAGE,
            docker_bin=settings.SANDBOX_DOCKER_BIN,
            memory=settings.SANDBOX_MEMORY,
            cpus=settings.SANDBOX_CPUS,
            output_tmpfs_mb=settings.SANDBOX_OUTPUT_TMPFS_MB,
            work_tmpfs_mb=settings.SANDBOX_WORK_TMPFS_MB,
            timeout_seconds=settings.SANDBOX_TIMEOUT_SECONDS,
            kernel_grace_seconds=settings.SANDBOX_KERNEL_GRACE_SECONDS,
            max_run_seconds=settings.SANDBOX_MAX_RUN_SECONDS,
            daemon_url=settings.SANDBOX_DAEMON_URL,
            daemon_token=settings.SANDBOX_DAEMON_TOKEN,
            daemon_secret=settings.SANDBOX_DAEMON_SECRET,
            daemon_timeout_grace=settings.SANDBOX_DAEMON_TIMEOUT_GRACE_SECONDS,
            pids_limit=settings.SANDBOX_PIDS_LIMIT,
            ulimit_nofile=settings.SANDBOX_ULIMIT_NOFILE,
            ulimit_nproc=settings.SANDBOX_ULIMIT_NPROC,
            ulimit_fsize_bytes=settings.SANDBOX_ULIMIT_FSIZE_BYTES,
            shm_mb=settings.SANDBOX_SHM_MB,
            output_max_files=settings.SANDBOX_OUTPUT_MAX_FILES,
            output_max_total_bytes=settings.SANDBOX_OUTPUT_MAX_TOTAL_BYTES,
            output_tmpfs_margin_mb=settings.SANDBOX_OUTPUT_TMPFS_MARGIN_MB,
            office_image=settings.SANDBOX_OFFICE_IMAGE,
            office_tmpfs_size_mb=settings.SANDBOX_OFFICE_TMPFS_MB,
            office_confinement=settings.SANDBOX_OFFICE_CONFINEMENT,
            office_timeout_seconds=settings.SANDBOX_OFFICE_TIMEOUT_SECONDS,
        )

    def with_office_image(self) -> "SandboxConfig":
        """The config for a run that uses the office image: its image and /app/office mount."""
        return replace(
            self, image=self.office_image, office_tmpfs_mb=self.office_tmpfs_size_mb
        )

    def with_office_memory(self) -> "SandboxConfig":
        """Memory for a non-persisted office run: at least 512 MB plus the office tmpfs."""
        return replace(
            self, memory=f"{max(self.memory_mb, 512) + self.office_tmpfs_mb}m"
        )

    def container_spec(self, *, run_id: str, host_root: str) -> ContainerSpec:
        return ContainerSpec(
            name=f"mokinjay-sandbox-{run_id}",
            image=self.image,
            memory=self.memory,
            cpus=self.cpus,
            memory_swap=self.memory,
            user=self.user,
            network=self.network,
            read_only=self.read_only,
            host_root=host_root,
            output_tmpfs_mb=self.output_tmpfs_mb,
            work_tmpfs_mb=self.work_tmpfs_mb,
            max_run_seconds=self.max_run_seconds,
            labels={"mokinjay.run": run_id},
            pids_limit=self.pids_limit,
            ulimit_nofile=self.ulimit_nofile,
            ulimit_nproc=self.ulimit_nproc,
            ulimit_fsize_bytes=self.ulimit_fsize_bytes,
            shm_mb=self.shm_mb,
            output_max_files=self.output_max_files,
            output_max_total_bytes=self.output_max_total_bytes,
            office_tmpfs_mb=self.office_tmpfs_mb,
        )

    @property
    def memory_mb(self) -> int:
        """The memory limit in megabytes, for the workspace budget."""
        value = self.memory.strip().lower()
        if value.endswith("g"):
            return int(value[:-1]) * 1024
        if value.endswith("m"):
            return int(value[:-1])
        raise ValueError(f"Unsupported memory limit {self.memory!r}")

    def with_persisted_output(self, *, office_tmpfs_mb: int = 0) -> "SandboxConfig":
        """The config for a run whose /app/output lasts for the whole run (spec R14).

        The output tmpfs holds the byte cap plus a margin, and the container's memory
        covers it, the office tmpfs and the work tmpfs on top of at least 512 MB.
        """
        output_tmpfs_mb = (
            -(-self.output_max_total_bytes // 2**20) + self.output_tmpfs_margin_mb
        )
        memory_mb = (
            max(self.memory_mb, 512)
            + output_tmpfs_mb
            + office_tmpfs_mb
            + self.work_tmpfs_mb
        )
        return replace(
            self,
            memory=f"{memory_mb}m",
            output_tmpfs_mb=output_tmpfs_mb,
            office_tmpfs_mb=office_tmpfs_mb,
        )

    def tiered(self, max_file_bytes: int) -> "SandboxConfig":
        """The config for a run whose largest attached file is `max_file_bytes`.

        Refuses above the upload ceiling rather than silently choosing the last tier:
        the route already prevents it, so reaching this means something bypassed it.
        """
        if max_file_bytes > MAX_FILE_BYTES:
            raise ValueError(
                f"A {max_file_bytes} byte file exceeds the {MAX_FILE_BYTES} byte sandbox ceiling"
            )
        memory, cpus, tmpfs = TIERS[0][1:]
        for threshold, tier_memory, tier_cpus, tier_tmpfs in TIERS:
            if max_file_bytes >= threshold:
                memory, cpus, tmpfs = tier_memory, tier_cpus, tier_tmpfs
        return replace(
            self,
            memory=memory,
            cpus=cpus,
            output_tmpfs_mb=tmpfs,
            work_tmpfs_mb=tmpfs,
        )


@runtime_checkable
class IsolationBackend(Protocol):
    """One way of isolating the kernel. Two exist: Docker and a plain subprocess."""

    name: ClassVar[str]

    def start(self) -> None:
        """Create the isolation and boot the kernel. Idempotent per instance."""

    def stop(self) -> None:
        """Tear the isolation down. Idempotent, and safe if `start` never ran."""

    def is_alive(self) -> bool:
        """Whether the kernel is still there to answer a job."""

    def run(self, request: JobRequest, timeout: float) -> KernelResponse:
        """Send one job and read its reply.

        `timeout` is the *host's* patience, which must exceed the job's own limit; it
        is the backstop for a job that defers signals. Raises `SandboxError` when the
        sandbox fails, which is not the same as the code failing.
        """

    def collect_outputs(self) -> list[tuple[str, bytes]]:
        """This job's generated files, as `(relative path, contents)` pairs."""

    def exec_as(
        self,
        uid: int,
        argv: list[str],
        timeout: float,
        env: dict[str, str] | None = None,
        *,
        workdir: str | None = None,
    ) -> "ExecOutcome":
        """Run one command in the sandbox as `uid` and return its raw outcome.

        Used only for the office launcher. Raises `SandboxError` when the sandbox
        itself fails (memory kill, container gone, backend without the capability).
        """


def kernel_failure(detail: str, *, oom_killed: bool) -> SandboxError:
    """A sandbox death, classified. Memory kill and plain crash are not the same thing."""
    if oom_killed:
        return SandboxError(
            ErrorKind.RESOURCE_LIMIT,
            "The sandbox was killed after exceeding its memory limit.",
            detail,
        )
    return SandboxError(
        ErrorKind.CONTAINER_ERROR,
        "The sandbox kernel stopped responding; the run's sandbox has been torn down.",
        detail,
    )


def docker_reachable(docker_bin: str, timeout: float = 15.0) -> bool:
    """Whether a real container can be started right now.

    `docker version` needs the socket for the server half, which is exactly the call
    that fails with `permission denied … /var/run/docker.sock` for a process that is
    not in the `docker` group. So this probe, and not a `shutil.which`, is what routes
    an unreachable socket to the fallback.
    """
    try:
        probe = subprocess.run(
            [docker_bin, "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


class SubprocessBackend:
    """The dev fallback: the same kernel, in a plain process, with the repository's venv.

    Weaker than Docker on purpose and by construction — there is no network namespace,
    no read-only root and no memory limit that a plain process can be given. It exists
    so the sandbox has one interface on a machine where `/var/run/docker.sock` cannot be
    reached, and so the interface itself is testable without a container.

    Its library set is the venv's, not the image's. `pandas` is not installed in
    `backend/venv`, so code that imports it fails here and succeeds in Docker. That
    difference is real, and it is stated rather than tested as if it were parity.
    """

    name = "subprocess"

    def __init__(
        self,
        spec: ContainerSpec,
        *,
        python: str | None = None,
        kernel_path: Path | None = None,
    ):
        self._spec = spec
        self._python = python or sys.executable
        self._kernel_path = Path(kernel_path) if kernel_path else KERNEL_PATH
        self._process: subprocess.Popen | None = None

    # -- lifecycle ---------------------------------------------------------- #

    def start(self) -> None:
        if self._process is not None:
            return
        for directory in (
            self._spec.host_ipc_dir,
            self._spec.host_data_dir,
            self._spec.host_work_dir,
            self._spec.host_output_dir,
        ):
            os.makedirs(directory, exist_ok=True)
        if os.path.exists(self._spec.host_socket_path):
            os.unlink(self._spec.host_socket_path)

        log = open(os.path.join(self._spec.host_root, "kernel.log"), "ab")
        try:
            self._process = subprocess.Popen(
                [
                    self._python,
                    str(self._kernel_path),
                    "--socket", self._spec.host_socket_path,
                    "--data-dir", self._spec.host_data_dir,
                    "--work-dir", self._spec.host_work_dir,
                    "--output-dir", self._spec.host_output_dir,
                    *persist_kernel_flags(self._spec),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )
        finally:
            log.close()
        try:
            _await_socket(self._spec.host_socket_path, self._process, self._kernel_log)
        except SandboxError:
            self.stop()
            raise

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if os.path.exists(self._spec.host_socket_path):
            os.unlink(self._spec.host_socket_path)

    def is_alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    # -- jobs --------------------------------------------------------------- #

    def run(self, request: JobRequest, timeout: float) -> KernelResponse:
        if not self.is_alive():
            raise kernel_failure("the sandbox process is not running", oom_killed=False)
        try:
            reply = send_request(self._spec.host_socket_path, request.to_payload(), timeout)
        except TimeoutError as exc:
            self.stop()
            raise SandboxError(
                ErrorKind.TIMEOUT,
                "The sandbox kernel did not answer in time; the run's sandbox has been torn down.",
                str(exc),
            ) from exc
        except OSError as exc:
            detail = f"{exc} {self._kernel_log()}".strip()
            self.stop()
            raise kernel_failure(detail, oom_killed=False) from exc
        return KernelResponse.from_payload(reply)

    def collect_outputs(self) -> list[tuple[str, bytes]]:
        return _collect_files(self._spec.host_output_dir, self._spec.output_caps)

    def exec_as(
        self,
        uid: int,
        argv: list[str],
        timeout: float,
        env: dict[str, str] | None = None,
        *,
        workdir: str | None = None,
    ) -> ExecOutcome:
        raise SandboxError(
            ErrorKind.BACKEND_UNAVAILABLE,
            "Office tools are not available on this sandbox backend.",
        )

    # -- helpers ------------------------------------------------------------ #

    def _kernel_log(self) -> str:
        path = os.path.join(self._spec.host_root, "kernel.log")
        if not os.path.exists(path):
            return ""
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8", "replace")[-2000:]


def _await_socket(
    socket_path: str,
    process: subprocess.Popen,
    log: Callable[[], str] | str,
    budget: float = 15.0,
):
    """Wait for the kernel to create its socket, or fail with what it printed."""
    import time

    get_log = log if callable(log) else (lambda: log)
    deadline = time.monotonic() + budget
    while time.monotonic() < deadline:
        if os.path.exists(socket_path):
            return
        if process.poll() is not None:
            log_output = get_log()
            if kernel_rejected_flags(log_output):
                raise SandboxError(ErrorKind.CONTAINER_ERROR, REBUILD_MESSAGE, log_output)
            raise SandboxError(
                ErrorKind.CONTAINER_ERROR,
                "The sandbox kernel exited before it was ready.",
                log_output or f"exit code {process.returncode}",
            )
        time.sleep(0.02)
    raise SandboxError(
        ErrorKind.CONTAINER_ERROR,
        "The sandbox kernel did not become ready in time.",
        get_log(),
    )


def _collect_files(root: str, caps=None) -> list[tuple[str, bytes]]:
    """Regular files under `root`, as `(relative posix path, contents)`, sorted.

    Symlinks, FIFOs, devices and directories are never read (a symlink would hand back
    a host file). With `caps` (an `OutputCaps`) the sorted list is admitted in order,
    judged by the lstat size before any content is read; `None` means uncapped.
    """
    from app.services.sandbox.output_caps import OutputCapper

    if not os.path.isdir(root):
        return []
    capper = OutputCapper(caps, source="subprocess") if caps is not None else None
    found: list[tuple[str, str, int]] = []
    for dirpath, _directories, names in os.walk(root):
        for name in names:
            full = os.path.join(dirpath, name)
            try:
                info = os.lstat(full)
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            found.append((os.path.relpath(full, root).replace(os.sep, "/"), full, info.st_size))
    collected: list[tuple[str, bytes]] = []
    for relative, full, size in sorted(found):
        if capper is not None and not capper.admit(relative, size):
            continue
        try:
            descriptor = os.open(full, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        with os.fdopen(descriptor, "rb") as handle:
            collected.append((relative, handle.read()))
    if capper is not None:
        capper.log_summary()
    return collected


BackendFactory = Callable[[ContainerSpec], IsolationBackend]


def select_backend(config: SandboxConfig) -> BackendFactory:
    """Choose the isolation backend, and refuse silently to run un-isolated.

    Returns a factory rather than an instance because the container spec — and the host
    directory tree it names — does not exist until a session actually starts.

    `"docker"` raising rather than falling back is the point of the setting: a
    deployment can require real isolation, and a silent downgrade to a backend that is
    not an isolation boundary is exactly the failure that setting prevents.
    """
    # Imported here, not at module scope: `docker_backend` imports this module, so a
    # top-level import back would be a cycle.
    from app.services.sandbox.docker_backend import DockerBackend

    if config.backend == "subprocess":
        return lambda spec: SubprocessBackend(spec)

    if config.backend == "docker":
        if not docker_reachable(config.docker_bin):
            raise SandboxError(
                ErrorKind.BACKEND_UNAVAILABLE,
                "SANDBOX_BACKEND is 'docker' but the Docker daemon is not reachable.",
                "Run `docker version` to see the error. A process started before the "
                "`docker` group was added reports `permission denied while trying to "
                "connect to the docker API at unix:///var/run/docker.sock`; run the "
                'command through the group, e.g. `newgrp docker -c "…"`, or start a new '
                "session so the group is picked up.",
            )
        return lambda spec: DockerBackend(spec, docker_bin=config.docker_bin)

    if config.backend == "instabox":
        if not config.daemon_url:
            raise SandboxError(
                ErrorKind.BACKEND_UNAVAILABLE,
                "SANDBOX_DAEMON_URL is not configured.",
            )
        from app.services.sandbox.instabox_backend import InstaboxBackend

        return lambda spec: InstaboxBackend(
            spec,
            base_url=config.daemon_url,
            token=config.daemon_token,
            secret=config.daemon_secret,
            timeout_grace=config.daemon_timeout_grace,
        )

    if config.backend != "auto":
        raise SandboxError(
            ErrorKind.BACKEND_UNAVAILABLE,
            f"SANDBOX_BACKEND must be 'auto', 'docker', 'subprocess' or 'instabox'; "
            f"got {config.backend!r}.",
        )

    if docker_reachable(config.docker_bin):
        return lambda spec: DockerBackend(spec, docker_bin=config.docker_bin)
    logger.warning(
        "Docker is not reachable; the sandbox is using the subprocess fallback, which "
        "is not an isolation boundary."
    )
    return lambda spec: SubprocessBackend(spec)

