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


# -- Instabox exec_as and the daemon office endpoint (Task 7) ----------------- #

import json  # noqa: E402
import time  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import httpx  # noqa: E402

from app.services.sandbox.daemon import app as daemon_app  # noqa: E402
from app.services.sandbox.daemon import store as store_module  # noqa: E402
from app.services.sandbox.daemon.auth import sign, verify  # noqa: E402
from app.services.sandbox.instabox_backend import InstaboxBackend  # noqa: E402

_SECRET = "test-daemon-secret"
_JOB = "0123456789abcdef"


def _spec(tmp_path):
    from app.services.sandbox.backends import ContainerSpec

    return ContainerSpec(
        name="mokinjay-sandbox-run1", image="mokinjay-sandbox-office:1", memory="256m",
        cpus="0.5", user="1000:1000", network="none", read_only=True,
        host_root=str(tmp_path), output_tmpfs_mb=64, work_tmpfs_mb=64, max_run_seconds=60,
    )


def _instabox(tmp_path, handler):
    return InstaboxBackend(
        _spec(tmp_path), base_url="http://daemon", token="t", secret=_SECRET,
        transport=httpx.MockTransport(handler),
    )


def _argv(confinement="enforce"):
    return office.launcher_argv(
        _JOB, "recalculate", source="a.xlsx", target="xlsx", confinement=confinement
    )


def test_instabox_exec_as_posts_the_fixed_body(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200, json={"exit_code": 0, "stdout": "ok", "stderr": "", "timed_out": False}
        )

    outcome = _instabox(tmp_path, handler).exec_as(10001, _argv(), 60)

    assert len(seen) == 1
    assert seen[0].url.path == "/sessions/mokinjay-sandbox-run1/office"
    assert json.loads(seen[0].read()) == {
        "job": _JOB, "mode": "recalculate", "source": "a.xlsx", "target": "xlsx",
        "timeout": 60,
    }
    assert verify(_SECRET, seen[0].headers["X-Mokinjay-Signature"], seen[0].read()) is None
    assert outcome == ExecOutcome(0, b"ok", b"", False)


@pytest.mark.parametrize(
    "uid, argv",
    [(0, None), (10001, ["sh", "-c", "x"])],
)
def test_instabox_exec_as_refuses_other_uid_and_foreign_argv(tmp_path, uid, argv):
    seen = []
    backend = _instabox(tmp_path, lambda r: seen.append(r) or httpx.Response(200, json={}))

    with pytest.raises(SandboxError) as caught:
        backend.exec_as(uid, argv or _argv(), 60)

    assert caught.value.info.kind == ErrorKind.INVALID_ARGS
    assert seen == []


def test_instabox_exec_as_maps_502_body(tmp_path):
    body = {"kind": "container_error", "message": "gone", "detail": None}
    backend = _instabox(tmp_path, lambda r: httpx.Response(502, json=body))

    with pytest.raises(SandboxError) as caught:
        backend.exec_as(10001, _argv(), 60)

    assert caught.value.info.kind == "container_error"
    assert caught.value.info.message == "gone"


@pytest.mark.parametrize(
    "status, body",
    [(405, {"detail": "Method Not Allowed"}), (404, {"detail": "Not Found"})],
)
def test_instabox_exec_as_old_daemon_names_the_fix(tmp_path, status, body):
    backend = _instabox(tmp_path, lambda r: httpx.Response(status, json=body))

    with pytest.raises(SandboxError) as caught:
        backend.exec_as(10001, _argv(), 60)

    assert caught.value.info.kind == ErrorKind.CONTAINER_ERROR
    assert "too old for office tools" in caught.value.info.message


def test_instabox_exec_as_daemon_404_keeps_the_ordinary_mapping(tmp_path):
    backend = _instabox(
        tmp_path, lambda r: httpx.Response(404, json={"detail": "unknown session"})
    )

    with pytest.raises(SandboxError) as caught:
        backend.exec_as(10001, _argv(), 60)

    assert "too old for office tools" not in caught.value.info.message


class _OfficeFake:
    instances: list["_OfficeFake"] = []

    def __init__(self, spec):
        self.spec = spec
        self.calls: list[tuple] = []
        self.error: SandboxError | None = None
        _OfficeFake.instances.append(self)

    def start(self):
        pass

    def stop(self):
        pass

    def is_alive(self):
        return True

    def run(self, request, timeout):
        raise AssertionError("not a kernel job")

    def collect_outputs(self):
        return []

    def exec_as(self, uid, argv, timeout, env=None, *, workdir=None):
        self.calls.append((uid, argv, timeout, workdir))
        if self.error:
            raise self.error
        return ExecOutcome(0, b"out", b"err", False)


@pytest.fixture
def daemon(monkeypatch, tmp_path):
    _OfficeFake.instances.clear()
    settings = SimpleNamespace(
        SANDBOX_DAEMON_SECRET=_SECRET, SANDBOX_DOCKER_BIN="docker",
        STORAGE_MAX_UPLOAD_BYTES=95 * 2**20, SANDBOX_KERNEL_GRACE_SECONDS=10.0,
        SANDBOX_OFFICE_CONFINEMENT="required",
    )
    monkeypatch.setattr(daemon_app, "get_settings", lambda: settings)
    monkeypatch.setattr(store_module, "get_settings", lambda: settings)
    monkeypatch.setattr(store_module, "SESSIONS_ROOT", tmp_path / "sessions")
    monkeypatch.setattr(store_module, "DockerBackend", _OfficeFake)
    service = store_module.SessionStore()
    monkeypatch.setattr(daemon_app, "store", service)
    return service


async def _signed(client, method, path, body: bytes, **kwargs):
    request = client.build_request(method, path, content=body, **kwargs)
    request.headers["X-Mokinjay-Signature"] = sign(_SECRET, int(time.time()), body)
    return await client.send(request)


async def _make_session(client):
    import io
    import tarfile

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w"):
        pass
    request = client.build_request(
        "POST", "/sessions",
        data={"session_id": "run-1", "spec": json.dumps({"max_run_seconds": 1800})},
        files={"data": ("data.tar", buffer.getvalue())},
    )
    body = request.read()
    request.headers["X-Mokinjay-Signature"] = sign(_SECRET, int(time.time()), body)
    assert (await client.send(request)).status_code == 201


def _office_body(**over):
    body = {"job": _JOB, "mode": "recalculate", "source": "a.xlsx", "target": "xlsx",
            "timeout": 60}
    body.update(over)
    return json.dumps(body).encode()


@pytest.fixture
async def client(daemon):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=daemon_app.app), base_url="http://daemon"
    ) as http:
        yield http


@pytest.mark.asyncio
async def test_daemon_office_route_runs_the_launcher_through_the_backend(client):
    await _make_session(client)

    response = await _signed(
        client, "POST", "/sessions/run-1/office", _office_body(),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 200
    assert response.json() == {"exit_code": 0, "stdout": "out", "stderr": "err",
                               "timed_out": False}
    uid, argv, timeout, workdir = _OfficeFake.instances[0].calls[0]
    assert uid == 10001
    assert argv == office.launcher_argv(
        _JOB, "recalculate", source="a.xlsx", target="xlsx", confinement="required"
    )
    assert workdir == "/app/office"
    assert timeout == 60


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "over",
    [{"job": "xyz"}, {"mode": "rm"}, {"source": "../a.xlsx"}, {"target": "exe"},
     {"timeout": 0}, {"timeout": 301}, {"source": "a/b.xlsx"}],
)
async def test_daemon_office_route_validation(client, over):
    await _make_session(client)

    response = await _signed(
        client, "POST", "/sessions/run-1/office", _office_body(**over),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert _OfficeFake.instances[0].calls == []


@pytest.mark.asyncio
async def test_daemon_office_route_refuses_unsigned_and_unknown_and_failures(client):
    await _make_session(client)
    headers = {"content-type": "application/json"}

    unsigned = await client.post("/sessions/run-1/office", content=_office_body(),
                                 headers=headers)
    unknown = await _signed(client, "POST", "/sessions/nope/office", _office_body(),
                            headers=headers)
    _OfficeFake.instances[0].error = SandboxError(ErrorKind.CONTAINER_ERROR, "gone", "d")
    failed = await _signed(client, "POST", "/sessions/run-1/office", _office_body(),
                           headers=headers)

    assert unsigned.status_code == 401
    assert unknown.status_code == 404
    assert failed.status_code == 502
    assert failed.json() == {"kind": "container_error", "message": "gone", "detail": "d"}


@pytest.mark.parametrize("code", [124, 137, 143, 1, 64, 78, 79, 80, 139])
def test_classify_outcome_kind_is_a_plain_string(code):
    # An enum member would print as "ErrorKind.TIMEOUT" in the tool's "Tool error (...)" text.
    info = office.classify_outcome(ExecOutcome(code, b"", b"", False))
    assert type(info.kind) is str
