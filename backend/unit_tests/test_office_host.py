"""Host side of the office tools: launcher argv, its parser and outcome classification."""

import dataclasses

import pytest

from app.services.sandbox import office
from app.services.sandbox.backends import ExecOutcome

JOB = "0123456789abcdef"


def test_launcher_argv_exact():
    argv = office.launcher_argv(
        JOB, "convert", source="input.doc", target="docx", confinement="required"
    )
    assert argv == [
        "/usr/local/bin/python", "/app/lo_launch.py",
        "--job", JOB, "--mode", "convert", "--source", "input.doc",
        "--target", "docx", "--confinement", "required",
    ]


def test_parse_round_trip():
    argv = office.launcher_argv(
        JOB, "recalculate", source="a.xlsx", target="xlsx", confinement="enforce"
    )
    assert office.parse_launcher_argv(argv) == office.OfficeRequest(
        job=JOB, mode="recalculate", source="a.xlsx", target="xlsx",
        confinement="enforce",
    )


def _argv(**over):
    kw = dict(job=JOB, mode="convert", source="a.doc", target="docx",
              confinement="required")
    kw.update(over)
    return office.launcher_argv(
        kw["job"], kw["mode"], source=kw["source"], target=kw["target"],
        confinement=kw["confinement"],
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["sh", "-c", "x"],
        _argv() + ["--extra"],
        _argv(job="ABC"),
        _argv(job="0123456789abcde"),
        _argv(mode="rm"),
        _argv(mode="recalculate", target="docx"),
        _argv(source="../x.xlsx"),
        _argv(source="a/b.xlsx"),
        _argv(confinement="strict"),
    ],
)
def test_parse_refuses(argv):
    assert office.parse_launcher_argv(argv) is None


def test_parse_refuses_another_script_path():
    argv = _argv()
    argv[1] = "/tmp/other.py"
    assert office.parse_launcher_argv(argv) is None


@pytest.mark.parametrize(
    "outcome,kind,message,detail",
    [
        (ExecOutcome(0, b"", b"", False), None, None, None),
        (ExecOutcome(-1, b"", b"", True), "timeout", None, None),
        (ExecOutcome(124, b"", b"", False), "timeout", None, None),
        (ExecOutcome(137, b"", b"", False), "timeout", None, None),
        (ExecOutcome(143, b"", b"", False), "timeout", None, None),
        (ExecOutcome(78, b"", b"", False), "container_error",
         "office confinement unavailable on this host", None),
        (ExecOutcome(79, b"", b"", False), "code_error", "unsafe job directory", None),
        (ExecOutcome(80, b"", b"", False), "code_error",
         "LibreOffice produced no output", None),
        (ExecOutcome(139, b"", b"segv", False), "code_error",
         "LibreOffice was killed by signal 11", "segv"),
        (ExecOutcome(159, b"", b"", False), "code_error",
         "LibreOffice was killed by signal 31", None),
        (ExecOutcome(1, b"", b"boom", False), "code_error", None, "boom"),
        (ExecOutcome(64, b"", b"", False), "code_error", None, None),
    ],
)
def test_classify_outcome_table(outcome, kind, message, detail):
    info = office.classify_outcome(outcome)
    if kind is None:
        assert info is None
        return
    assert info.kind == kind
    if message is not None:
        assert info.message == message
    assert (info.detail or None) == detail


def test_classify_stderr_tail_is_500_characters():
    info = office.classify_outcome(ExecOutcome(1, b"", b"x" * 900 + b"\xff", False))
    assert len(info.detail) == 500


def test_exec_outcome_is_frozen():
    out = ExecOutcome(0, b"", b"", False)
    with pytest.raises(dataclasses.FrozenInstanceError):
        out.exit_code = 1  # type: ignore[misc]


# -- exec_as on the backends (Task 6) ---------------------------------------- #

import subprocess  # noqa: E402

from app.services.sandbox.backends import (  # noqa: E402
    IsolationBackend,
    SandboxConfig,
    SubprocessBackend,
)
from app.services.sandbox.docker_backend import DockerBackend  # noqa: E402
from app.services.sandbox.errors import ErrorKind, SandboxError  # noqa: E402


class _Exec:
    """A scripted `subprocess.run`: `memory.events` reads and the exec call are told apart."""

    def __init__(self, monkeypatch, *, exit_code=0, stdout=b"", stderr=b"",
                 events=("low 0\noom_kill 0\n", "low 0\noom_kill 0\n"), raises=None):
        self.calls = []
        self.events = list(events)
        self.exit_code, self.stdout, self.stderr, self.raises = exit_code, stdout, stderr, raises
        monkeypatch.setattr("app.services.sandbox.docker_backend.subprocess.run", self)

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if "cat" in cmd:
            text = self.events.pop(0) if self.events else None
            if text is None:
                return subprocess.CompletedProcess(cmd, 1, b"", b"no such file")
            return subprocess.CompletedProcess(cmd, 0, text.encode(), b"")
        if self.raises:
            raise self.raises
        return subprocess.CompletedProcess(cmd, self.exit_code, self.stdout, self.stderr)

    def exec_calls(self):
        return [(c, k) for c, k in self.calls if "timeout" in c]


def _docker(tmp_path, monkeypatch, **script):
    spec = SandboxConfig().with_office_image().container_spec(run_id="t6", host_root=str(tmp_path))
    backend = DockerBackend(spec)
    backend._container_id = "cid"
    fake = _Exec(monkeypatch, **script)
    return backend, fake


def test_docker_exec_as_command_line(tmp_path, monkeypatch):
    backend, fake = _docker(tmp_path, monkeypatch)
    backend.exec_as(10001, ["x", "y"], 60, {"A": "1"}, workdir="/app/office")
    (cmd, kwargs), = fake.exec_calls()
    assert cmd == [backend._docker_bin, "exec", "--user", "10001:10001", "--workdir", "/app/office",
                   "--env", "A=1", "cid", "timeout", "-s", "TERM", "-k", "5", "60", "x", "y"]
    assert kwargs["timeout"] == 65


def test_docker_exec_as_caps_output(tmp_path, monkeypatch):
    backend, _ = _docker(tmp_path, monkeypatch, stdout=b"a" * 100_000, stderr=b"b" * 100_000)
    outcome = backend.exec_as(10001, ["x"], 60)
    assert len(outcome.stdout) == 65_536 and len(outcome.stderr) == 65_536


def test_docker_exec_as_client_timeout(tmp_path, monkeypatch):
    backend, _ = _docker(tmp_path, monkeypatch, raises=subprocess.TimeoutExpired("docker", 65))
    assert backend.exec_as(10001, ["x"], 60) == ExecOutcome(
        exit_code=-1, stdout=b"", stderr=b"", timed_out=True
    )


def test_docker_exec_as_oom_kill_event_raises_resource_limit(tmp_path, monkeypatch):
    backend, _ = _docker(tmp_path, monkeypatch, exit_code=137,
                         events=("oom_kill 0\n", "oom_kill 1\n"))
    monkeypatch.setattr(backend, "_oom_killed", lambda: False)
    with pytest.raises(SandboxError) as caught:
        backend.exec_as(10001, ["x"], 60)
    assert caught.value.info.kind == ErrorKind.RESOURCE_LIMIT.value


def test_docker_exec_as_oom_killed_flag_raises_resource_limit(tmp_path, monkeypatch):
    backend, _ = _docker(tmp_path, monkeypatch, exit_code=137)
    monkeypatch.setattr(backend, "_oom_killed", lambda: True)
    with pytest.raises(SandboxError) as caught:
        backend.exec_as(10001, ["x"], 60)
    assert caught.value.info.kind == ErrorKind.RESOURCE_LIMIT.value


def test_docker_exec_as_no_oom_growth_returns_the_outcome(tmp_path, monkeypatch):
    backend, _ = _docker(tmp_path, monkeypatch, exit_code=137)
    monkeypatch.setattr(backend, "_oom_killed", lambda: False)
    assert backend.exec_as(10001, ["x"], 60).exit_code == 137


def test_docker_exec_as_unreadable_memory_events_counts_as_no_growth(tmp_path, monkeypatch):
    backend, _ = _docker(tmp_path, monkeypatch, exit_code=137, events=(None, None))
    monkeypatch.setattr(backend, "_oom_killed", lambda: False)
    assert backend.exec_as(10001, ["x"], 60).exit_code == 137


def test_docker_exec_as_container_gone_raises_container_error(tmp_path, monkeypatch):
    backend, _ = _docker(tmp_path, monkeypatch, exit_code=1)
    monkeypatch.setattr(backend, "is_alive", lambda: False)
    with pytest.raises(SandboxError) as caught:
        backend.exec_as(10001, ["x"], 60)
    assert caught.value.info.kind == ErrorKind.CONTAINER_ERROR.value
    assert caught.value.info.message == "The sandbox container is gone."

    monkeypatch.setattr(backend, "is_alive", lambda: True)
    assert backend.exec_as(10001, ["x"], 60).exit_code == 1


@pytest.mark.parametrize("code", [64, 78, 79, 80, 124, 137, 143])
def test_docker_exec_as_known_codes_never_probe_the_container(tmp_path, monkeypatch, code):
    backend, _ = _docker(tmp_path, monkeypatch, exit_code=code)

    def boom():
        raise AssertionError("is_alive must not be called")

    monkeypatch.setattr(backend, "is_alive", boom)
    monkeypatch.setattr(backend, "_oom_killed", lambda: False)
    assert backend.exec_as(10001, ["x"], 60).exit_code == code


def test_docker_exec_as_exec_failed_to_start(tmp_path, monkeypatch):
    backend, _ = _docker(tmp_path, monkeypatch, exit_code=125)
    with pytest.raises(SandboxError) as caught:
        backend.exec_as(10001, ["x"], 60)
    assert caught.value.info.kind == ErrorKind.CONTAINER_ERROR.value


def test_docker_exec_as_without_a_container(tmp_path):
    spec = SandboxConfig().container_spec(run_id="t6", host_root=str(tmp_path))
    with pytest.raises(SandboxError) as caught:
        DockerBackend(spec).exec_as(10001, ["x"], 60)
    assert caught.value.info.kind == ErrorKind.CONTAINER_ERROR.value


def test_subprocess_backend_exec_as_refuses(tmp_path):
    spec = SandboxConfig().container_spec(run_id="t6", host_root=str(tmp_path))
    with pytest.raises(SandboxError) as caught:
        SubprocessBackend(spec).exec_as(10001, ["x"], 60)
    assert caught.value.info.kind == ErrorKind.BACKEND_UNAVAILABLE.value
    assert caught.value.info.message == "Office tools are not available on this sandbox backend."


def test_a_subprocess_backend_still_satisfies_the_protocol(tmp_path):
    spec = SandboxConfig().container_spec(run_id="t6", host_root=str(tmp_path))
    assert isinstance(SubprocessBackend(spec), IsolationBackend)


def test_require_image_names_the_office_build_command(tmp_path, monkeypatch):
    def missing(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "no such image")

    monkeypatch.setattr("app.services.sandbox.docker_backend.subprocess.run", missing)
    office_spec = SandboxConfig().with_office_image().container_spec(run_id="t6", host_root=str(tmp_path))
    with pytest.raises(SandboxError) as caught:
        DockerBackend(office_spec)._require_image()
    assert "docker/office/build.sh 1" in caught.value.info.message
    base_spec = SandboxConfig().container_spec(run_id="t6", host_root=str(tmp_path))
    with pytest.raises(SandboxError) as caught:
        DockerBackend(base_spec)._require_image()
    assert "docker build -f docker/Dockerfile.sandbox" in caught.value.info.message
