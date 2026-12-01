"""The Docker isolation backend: the kernel in a container (ADR-010).

Drives the `docker` CLI through `subprocess` rather than the docker Python SDK. Two
reasons. It is not a new dependency, and the repository root contains a `docker/`
directory of Dockerfiles, so `import docker` with the root on `sys.path` resolves to
that directory as a namespace package — an SDK import would be silently shadowed there.

Isolation is entirely in the flags, so they are built in one place
(`DockerBackend._run_command`) where a reader can see all of them at once.
"""

import os
import subprocess
import tarfile
import time
from datetime import datetime, timezone

from app.logging import logger
from app.services.sandbox.backends import (
    REBUILD_MESSAGE,
    ContainerSpec,
    ExecOutcome,
    SandboxConfig,
    _collect_files,
    kernel_failure,
    kernel_rejected_flags,
    persist_kernel_flags,
)
from app.services.sandbox.errors import ErrorKind, SandboxError
from app.services.sandbox.output_caps import read_tar_capped
from app.services.sandbox.protocol import JobRequest, KernelResponse, send_request

SANDBOX_ROOT = "/app"
DATA_DIR = "/app/data"
WORK_DIR = "/app/work"
OUTPUT_DIR = "/app/output"
IPC_DIR = "/app/ipc"
KERNEL_PATH_IN_IMAGE = "/app/kernel.py"
OFFICE_DIR = "/app/office"
# Exit codes the launcher or `timeout` produce on purpose: no need to probe the container.
_EXEC_KNOWN_CODES = frozenset({0, 64, 78, 79, 80, 124, 137, 143})
_EXEC_STREAM_CAP = 65_536
SWEEP_LABEL = "mokinjay.sandbox=1"
# Appended to every writable tmpfs: nothing in scratch space may be executed, run setuid
# or act as a device node.
TMPFS_HARDENING = "noexec,nosuid,nodev"
# The kernel (and every job it runs) sees only these variables: the container image and
# `docker exec` environment is not trusted to be empty.
KERNEL_ENV = (
    ("PATH", "/usr/local/bin:/usr/bin:/bin"),
    ("HOME", "/app/work"),
    ("LANG", "C.UTF-8"),
    ("PYTHONUNBUFFERED", "1"),
    ("PYTHONDONTWRITEBYTECODE", "1"),
)


class DockerBackend:
    """Runs the kernel in one container per run."""

    name = "docker"

    def __init__(
        self,
        spec: ContainerSpec,
        *,
        docker_bin: str = "docker",
        command_timeout: float = 60.0,
    ):
        self._spec = spec
        self._docker_bin = docker_bin
        self._command_timeout = command_timeout
        self._container_id: str | None = None

    # -- lifecycle ---------------------------------------------------------- #

    def start(self) -> None:
        if self._container_id is not None:
            return
        self._require_image()

        # The second of the four bounds that keep a leaked container from surviving a
        # parent that died without calling stop(). The first is the container's own
        # `sleep <max_run_seconds>`, which stops it; `--rm` then removes it. This
        # catches the window in which that `sleep` has not expired yet.
        sweep(self._docker_bin, self._spec.max_run_seconds)

        os.makedirs(self._spec.host_ipc_dir, exist_ok=True)
        os.makedirs(self._spec.host_data_dir, exist_ok=True)

        result = subprocess.run(
            self._run_command(),
            capture_output=True,
            text=True,
            timeout=self._command_timeout,
        )
        if result.returncode != 0:
            raise SandboxError(
                ErrorKind.CONTAINER_ERROR,
                "The sandbox container could not be created.",
                (result.stderr or result.stdout).strip(),
            )
        self._container_id = result.stdout.strip()
        logger.info(
            f"Sandbox container {self._container_id[:12]} up for {self._spec.name}"
        )

        exec_result = subprocess.run(
            [
                self._docker_bin,
                "exec",
                "-d",
                self._container_id,
                "sh",
                "-c",
                self._kernel_command(),
            ],
            capture_output=True,
            text=True,
            timeout=self._command_timeout,
        )
        if exec_result.returncode != 0:
            self.stop()
            raise SandboxError(
                ErrorKind.CONTAINER_ERROR,
                "The sandbox kernel could not be started.",
                (exec_result.stderr or exec_result.stdout).strip(),
            )

        try:
            self._await_socket()
        except SandboxError:
            self.stop()
            raise

    def _kernel_command(self) -> str:
        """The `sh -c` body that starts the kernel. Persist flags only in persist mode."""
        kernel_env = " ".join(f"{key}={value}" for key, value in KERNEL_ENV)
        flags = "".join(f"{flag} " for flag in persist_kernel_flags(self._spec))
        return (
            f"exec env -i {kernel_env} python {KERNEL_PATH_IN_IMAGE} "
            f"--socket {IPC_DIR}/{self._spec.socket_name} "
            f"--data-dir {DATA_DIR} "
            f"--work-dir {WORK_DIR} "
            f"--output-dir {OUTPUT_DIR} "
            f"{flags}"
            f"> {IPC_DIR}/kernel.log 2>&1"
        )

    def stop(self) -> None:
        container_id, self._container_id = self._container_id, None
        if container_id is not None:
            subprocess.run(
                [self._docker_bin, "rm", "-f", container_id],
                capture_output=True,
                text=True,
                timeout=self._command_timeout,
            )
        if os.path.exists(self._spec.host_socket_path):
            os.unlink(self._spec.host_socket_path)

    def is_alive(self) -> bool:
        if self._container_id is None:
            return False
        result = subprocess.run(
            [self._docker_bin, "inspect", "--format", "{{.State.Running}}", self._container_id],
            capture_output=True,
            text=True,
            timeout=self._command_timeout,
        )
        return result.returncode == 0 and result.stdout.strip() == "true"

    # -- jobs --------------------------------------------------------------- #

    def run(self, request: JobRequest, timeout: float) -> KernelResponse:
        if not self.is_alive():
            raise kernel_failure("the sandbox container is not running", oom_killed=False)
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
            oom_killed = self._oom_killed()
            self.stop()
            raise kernel_failure(str(exc), oom_killed=oom_killed) from exc
        return KernelResponse.from_payload(reply)

    def exec_as(
        self,
        uid: int,
        argv: list[str],
        timeout: float,
        env: dict[str, str] | None = None,
        *,
        workdir: str | None = None,
    ) -> ExecOutcome:
        """Run `argv` as `uid` under `timeout -s TERM -k 5`, and classify sandbox failures.

        Order after the exec: client timeout, docker's own failure (125), memory kill
        (exit 137 with a grown `oom_kill` counter or the OOMKilled flag), container
        gone (an exit code the launcher does not use), then the outcome.
        """
        if self._container_id is None:
            raise SandboxError(ErrorKind.CONTAINER_ERROR, "The sandbox container is not running.")
        before = self._oom_events()
        command = [self._docker_bin, "exec", "--user", f"{uid}:{uid}"]
        if workdir:
            command += ["--workdir", workdir]
        for key, value in (env or {}).items():
            command += ["--env", f"{key}={value}"]
        command += [
            self._container_id, "timeout", "-s", "TERM", "-k", "5", f"{timeout:g}", *argv,
        ]
        try:
            result = subprocess.run(command, capture_output=True, timeout=timeout + 5)
        except subprocess.TimeoutExpired:
            return ExecOutcome(exit_code=-1, stdout=b"", stderr=b"", timed_out=True)
        if result.returncode == 125:
            raise SandboxError(
                ErrorKind.CONTAINER_ERROR,
                "The sandbox command could not be started.",
                (result.stderr or b"").decode("utf-8", "replace")[-500:],
            )
        if result.returncode == 137:
            after = self._oom_events()
            grew = before is not None and after is not None and after > before
            if grew or self._oom_killed():
                raise SandboxError(
                    ErrorKind.RESOURCE_LIMIT,
                    "The sandbox was killed after exceeding its memory limit.",
                )
        elif result.returncode not in _EXEC_KNOWN_CODES and not self.is_alive():
            raise SandboxError(ErrorKind.CONTAINER_ERROR, "The sandbox container is gone.")
        return ExecOutcome(
            exit_code=result.returncode,
            stdout=(result.stdout or b"")[:_EXEC_STREAM_CAP],
            stderr=(result.stderr or b"")[:_EXEC_STREAM_CAP],
            timed_out=False,
        )

    def _oom_events(self) -> int | None:
        """The container cgroup's `oom_kill` counter, or None when it cannot be read."""
        if self._container_id is None:
            return None
        result = subprocess.run(
            [self._docker_bin, "exec", self._container_id, "cat", "/sys/fs/cgroup/memory.events"],
            capture_output=True,
            timeout=self._command_timeout,
        )
        if result.returncode != 0:
            return None
        for line in (result.stdout or b"").decode("utf-8", "replace").splitlines():
            name, _, value = line.partition(" ")
            if name == "oom_kill" and value.strip().isdigit():
                return int(value)
        return None

    def collect_outputs(self) -> list[tuple[str, bytes]]:
        """This job's files, pulled out of the output tmpfs.

        ADR-010 makes `/app/output` a tmpfs, and `docker cp` cannot copy from tmpfs mounts
        because it resolves against host overlay layers rather than the container's mount
        namespace. We extract files using a tar stream via `docker exec`.
        """
        if self._container_id is None:
            return []
        tar_proc = None
        try:
            tar_proc = subprocess.Popen(
                [self._docker_bin, "exec", self._container_id, "tar", "-C", OUTPUT_DIR, "-cf", "-", "."],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            entries = self._read_output_stream(tar_proc.stdout)
            tar_proc.wait(timeout=self._command_timeout)
        except Exception as exc:
            logger.warning(f"Collecting sandbox output failed: {exc}")
            if tar_proc is not None and tar_proc.poll() is None:
                try:
                    tar_proc.kill()
                    tar_proc.wait(timeout=5)
                except Exception:
                    pass
            return []
        return entries

    def _read_output_stream(self, fileobj) -> list[tuple[str, bytes]]:
        """Regular files from a tar stream, within the output caps, sorted by path.

        Nothing is extracted to disk: members are read straight from the stream, so a
        link, device or FIFO in the container cannot reach the host filesystem.
        """
        with tarfile.open(fileobj=fileobj, mode="r|*") as archive:
            entries = read_tar_capped(archive, self._spec.output_caps, source="docker")
        return sorted(entries)

    # -- the flags ---------------------------------------------------------- #

    def _run_command(self) -> list[str]:
        """Every isolation flag, in one place, in one order."""
        command = [
            self._docker_bin, "run", "-d", "--rm",
            "--name", self._spec.name,
            "--label", SWEEP_LABEL,
            *[f"--label={key}={value}" for key, value in self._spec.labels.items()],
            "--memory", self._spec.memory,
            "--memory-swap", self._spec.memory_swap or self._spec.memory,
            "--cpus", self._spec.cpus,
            "--network", self._spec.network,
            "--user", self._spec.user,
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges=true",
            "--pids-limit", str(self._spec.pids_limit),
            "--ulimit", f"nofile={self._spec.ulimit_nofile}:{self._spec.ulimit_nofile}",
            "--ulimit", f"fsize={self._spec.ulimit_fsize_bytes}:{self._spec.ulimit_fsize_bytes}",
            "--ulimit", f"nproc={self._spec.ulimit_nproc}:{self._spec.ulimit_nproc}",
            "--tmpfs", f"{WORK_DIR}:size={self._spec.work_tmpfs_mb}m,mode=1777,{TMPFS_HARDENING}",
            "--tmpfs", f"{OUTPUT_DIR}:size={self._spec.output_tmpfs_mb}m,mode=1777,{TMPFS_HARDENING}",
            "--tmpfs", f"/dev/shm:size={self._spec.shm_mb}m,{TMPFS_HARDENING}",
            "-v", f"{self._spec.host_ipc_dir}:{IPC_DIR}:rw",
            "-v", f"{self._spec.host_data_dir}:{DATA_DIR}:ro",
            "--workdir", WORK_DIR,
        ]
        if self._spec.office_tmpfs_mb > 0:
            command[command.index("-v"):command.index("-v")] = [
                "--tmpfs",
                f"{OFFICE_DIR}:size={self._spec.office_tmpfs_mb}m,mode=1777,{TMPFS_HARDENING}",
            ]
        if self._spec.read_only:
            command.append("--read-only")
        # The container's main process. Its exit is what bounds the container's life
        # when nothing else can: `--rm` then removes it.
        command += [self._spec.image, "sleep", str(self._spec.max_run_seconds)]
        return command

    # -- helpers ------------------------------------------------------------ #

    def _require_image(self) -> None:
        result = subprocess.run(
            [self._docker_bin, "image", "inspect", self._spec.image],
            capture_output=True,
            text=True,
            timeout=self._command_timeout,
        )
        if result.returncode != 0:
            if "office" in self._spec.image:
                build = "bash docker/office/build.sh 1"
            else:
                build = f"docker build -f docker/Dockerfile.sandbox -t {self._spec.image} ."
            raise SandboxError(
                ErrorKind.IMAGE_MISSING,
                f"The sandbox image {self._spec.image} is not built. Build it with: {build}",
                (result.stderr or result.stdout).strip(),
            )

    def _await_socket(self, budget: float = 30.0) -> None:
        deadline = time.monotonic() + budget
        while time.monotonic() < deadline:
            if not self.is_alive():
                raise SandboxError(
                    ErrorKind.CONTAINER_ERROR,
                    "The sandbox container exited unexpectedly during startup.",
                    self._container_logs(),
                )
            if os.path.exists(self._spec.host_socket_path):
                return
            if self._spec.persist_output and kernel_rejected_flags(self._kernel_log_text()):
                raise SandboxError(ErrorKind.CONTAINER_ERROR, REBUILD_MESSAGE)
            time.sleep(0.05)
        raise SandboxError(
            ErrorKind.CONTAINER_ERROR,
            "The sandbox kernel did not become ready in time.",
            self._container_logs(),
        )

    def _oom_killed(self) -> bool:
        if self._container_id is None:
            return False
        result = subprocess.run(
            [self._docker_bin, "inspect", "--format", "{{.State.OOMKilled}}", self._container_id],
            capture_output=True,
            text=True,
            timeout=self._command_timeout,
        )
        return result.returncode == 0 and result.stdout.strip() == "true"

    def _kernel_log_text(self) -> str:
        try:
            with open(
                os.path.join(self._spec.host_ipc_dir, "kernel.log"),
                "r", encoding="utf-8", errors="replace",
            ) as handle:
                return handle.read()
        except OSError:
            return ""

    def _container_logs(self) -> str:
        logs = []
        kernel_log = os.path.join(self._spec.host_ipc_dir, "kernel.log")
        if os.path.exists(kernel_log):
            try:
                with open(kernel_log, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read().strip()
                    if content:
                        logs.append(content)
            except OSError:
                pass
        if self._container_id is not None:
            result = subprocess.run(
                [self._docker_bin, "logs", "--tail", "40", self._container_id],
                capture_output=True,
                text=True,
                timeout=self._command_timeout,
            )
            docker_log = (result.stdout + result.stderr).strip()
            if docker_log:
                logs.append(docker_log)
        return "\n".join(filter(None, logs)).strip()


def sweep(docker_bin: str, ttl_seconds: int, *, timeout: float = 30.0) -> int:
    """Remove sandbox containers older than the maximum run length.

    Removes only containers carrying `mokinjay.sandbox=1`: a container this project did
    not create is never a candidate.
    """
    try:
        listed = subprocess.run(
            [
                docker_bin, "ps", "-aq",
                "--filter", f"label={SWEEP_LABEL}",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return 0
    ids = listed.stdout.split()
    if not ids:
        return 0
    try:
        inspected = subprocess.run(
            [docker_bin, "inspect", "--format", "{{.Id}} {{.State.StartedAt}}", *ids],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return 0
    stale_ids = []
    now = datetime.now(timezone.utc)
    for line in inspected.stdout.strip().splitlines():
        if not line:
            continue
        parts = line.split()
        if len(parts) != 2:
            continue
        cid, started_at_str = parts
        try:
            iso_str = started_at_str
            if iso_str.endswith("Z"):
                iso_str = iso_str[:-1] + "+00:00"
            if "." in iso_str:
                base, rest = iso_str.split(".")
                tz_idx = max(rest.find("+"), rest.find("-"))
                frac, tz = (rest[:6], rest[tz_idx:]) if tz_idx != -1 else (rest[:6], "+00:00")
                iso_str = f"{base}.{frac}{tz}"
            dt = datetime.fromisoformat(iso_str)
            age = (now - dt).total_seconds()
            if age >= ttl_seconds:
                stale_ids.append(cid)
        except Exception:
            continue

    if not stale_ids:
        return 0
    subprocess.run(
        [docker_bin, "rm", "-f", *stale_ids],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    logger.info(f"Swept {len(stale_ids)} stale sandbox container(s)")
    return len(stale_ids)



def office_image_ready(config: SandboxConfig) -> bool:
    """Whether the office image can be used on this host.

    Docker and auto backends inspect the image; any other backend answers True (the
    Instabox daemon checks when the session starts).
    """
    if config.backend not in ("docker", "auto"):
        return True
    try:
        result = subprocess.run(
            [config.docker_bin, "image", "inspect", config.office_image],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0
