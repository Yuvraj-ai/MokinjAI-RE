"""Persist mode plumbing (area b, task 9): spec field, kernel command, daemon, memory."""

import json
import subprocess
import time
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.services.sandbox import backends as backends_module
from app.services.sandbox import docker_backend
from app.services.sandbox.backends import ContainerSpec, SandboxConfig, SubprocessBackend
from app.services.sandbox.daemon import app as daemon_app
from app.services.sandbox.daemon.auth import sign
from app.services.sandbox.daemon.store import InvalidSession, _container_spec
from app.services.sandbox.docker_backend import DockerBackend
from app.services.sandbox.errors import ErrorKind, SandboxError
from app.services.sandbox.instabox_backend import _spec_fields
from app.services.sandbox.protocol import KernelResponse
from unit_tests.test_sandbox_daemon_jobs import (  # noqa: F401  (fixtures reused)
    FakeBackend,
    SECRET,
    clear_instances,
    create_session,
    daemon,
)

LEGACY_SHELL = (
    "exec env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/app/work LANG=C.UTF-8 "
    "PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 python /app/kernel.py "
    "--socket /app/ipc/kernel.sock --data-dir /app/data --work-dir /app/work "
    "--output-dir /app/output > /app/ipc/kernel.log 2>&1"
)


def make_spec(tmp_path, **overrides) -> ContainerSpec:
    spec = SandboxConfig().container_spec(run_id="x", host_root=str(tmp_path))
    from dataclasses import replace

    return replace(spec, **overrides)


def started_shell(monkeypatch, spec) -> str:
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="cid123\n", stderr="")

    monkeypatch.setattr(docker_backend.subprocess, "run", fake_run)
    monkeypatch.setattr(docker_backend, "sweep", lambda *a, **k: 0)
    monkeypatch.setattr(DockerBackend, "_require_image", lambda self: None)
    monkeypatch.setattr(DockerBackend, "_await_socket", lambda self, budget=30.0: None)
    DockerBackend(spec).start()
    return next(c for c in calls if "exec" in c and "sh" in c)[-1]


def test_setting_default_margin():
    assert Settings.model_fields["SANDBOX_OUTPUT_TMPFS_MARGIN_MB"].default == 16


def test_container_spec_carries_persist_output_and_defaults_false(tmp_path):
    assert make_spec(tmp_path).persist_output is False
    assert make_spec(tmp_path, persist_output=True).persist_output is True


def test_legacy_kernel_command_is_byte_identical(tmp_path, monkeypatch):
    shell = started_shell(monkeypatch, make_spec(tmp_path))
    assert shell == LEGACY_SHELL
    assert "--persist-output" not in shell
    assert "--max-output" not in shell


def test_persist_kernel_command_has_cap_flags_and_persist_flag(tmp_path, monkeypatch):
    shell = started_shell(monkeypatch, make_spec(tmp_path, persist_output=True))
    assert shell.startswith(LEGACY_SHELL.split(" > ")[0])
    assert "--max-output-files 50 --max-output-bytes 209715200 --persist-output" in shell
    assert shell.endswith("> /app/ipc/kernel.log 2>&1")


def test_subprocess_backend_legacy_argv_has_no_new_flags(tmp_path, monkeypatch):
    argv = captured_subprocess_argv(tmp_path, monkeypatch, make_spec(tmp_path))
    assert "--persist-output" not in argv
    assert "--max-output-files" not in argv


def test_subprocess_backend_passes_the_same_flags(tmp_path, monkeypatch):
    argv = captured_subprocess_argv(
        tmp_path, monkeypatch, make_spec(tmp_path, persist_output=True)
    )
    tail = argv[argv.index("--max-output-files") :]
    assert tail == [
        "--max-output-files", "50", "--max-output-bytes", "209715200", "--persist-output",
    ]


def captured_subprocess_argv(tmp_path, monkeypatch, spec) -> list[str]:
    captured = {}

    class FakeProcess:
        returncode = None

        def poll(self):
            return None

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        return FakeProcess()

    monkeypatch.setattr(backends_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(backends_module, "_await_socket", lambda *a, **k: None)
    SubprocessBackend(spec).start()
    return captured["argv"]


def test_an_old_image_that_rejects_the_flags_gets_the_rebuild_message(tmp_path, monkeypatch):
    spec = make_spec(tmp_path, persist_output=True)
    backend = DockerBackend(spec)
    Path(spec.host_ipc_dir).mkdir(parents=True)
    Path(spec.host_ipc_dir, "kernel.log").write_text(
        "kernel.py: error: unrecognized arguments: --max-output-files 50 --persist-output\n"
    )
    monkeypatch.setattr(DockerBackend, "is_alive", lambda self: True)
    monkeypatch.setattr(DockerBackend, "_container_logs", lambda self: "")
    with pytest.raises(SandboxError) as caught:
        backend._await_socket(budget=2.0)
    assert caught.value.info.kind == ErrorKind.CONTAINER_ERROR
    assert "rebuild mokinjay-sandbox" in caught.value.info.message


def test_memory_formula(tmp_path):
    base = SandboxConfig()
    persisted = base.with_persisted_output()
    assert persisted is not base
    assert persisted.memory_mb == 792
    assert persisted.output_tmpfs_mb == 216
    assert persisted.work_tmpfs_mb == 64
    assert base.memory_mb == 256
    tiered = SandboxConfig().tiered(60 * 2**20).with_persisted_output()
    assert tiered.memory_mb == 1496
    office = SandboxConfig().with_persisted_output(office_tmpfs_mb=128)
    assert office.memory_mb == 920
    spec = office.container_spec(run_id="x", host_root=str(tmp_path))
    assert spec.office_tmpfs_mb == 128
    assert spec.memory == spec.memory_swap == "920m"


def test_instabox_spec_fields_include_persist_output(tmp_path):
    assert _spec_fields(make_spec(tmp_path))["persist_output"] is False
    assert _spec_fields(make_spec(tmp_path, persist_output=True))["persist_output"] is True


def test_daemon_reads_persist_output_strictly(tmp_path):
    assert _container_spec("s", tmp_path, {}).persist_output is False
    assert _container_spec("s", tmp_path, {"persist_output": True}).persist_output is True
    for bad in ("yes", 1, None):
        with pytest.raises(InvalidSession):
            _container_spec("s", tmp_path, {"persist_output": bad})


@pytest.mark.asyncio
async def test_daemon_passes_fileop_jobs_and_the_files_field_through(daemon, monkeypatch):
    files = {
        "delta": {"added": ["a"], "changed": [], "removed": []},
        "delivered": [],
        "not_delivered": [],
    }
    seen = []

    def run(self, request, timeout):
        seen.append(request)
        return KernelResponse(status="ok", result={"text": "x"}, files=files)

    monkeypatch.setattr(FakeBackend, "run", run)
    async with AsyncClient(transport=ASGITransport(app=daemon_app.app), base_url="http://daemon") as client:
        await create_session(client)
        body = json.dumps(
            {
                "job_id": "job-fileop",
                "request": {
                    "kind": "fileop",
                    "timeout": 5,
                    "tool_name": "read",
                    "tool_args": {"path": "a"},
                },
            }
        ).encode()
        request = client.build_request(
            "POST", "/sessions/run-1/jobs", content=body,
            headers={"content-type": "application/json"},
        )
        request.headers["X-Mokinjay-Signature"] = sign(SECRET, int(time.time()), body)
        response = await client.send(request)
    assert response.status_code == 200
    assert seen[0].kind == "fileop"
    assert response.json()["files"] == files


_REPO_ROOT = Path(__file__).resolve().parents[2]


def test_dockerfile_copies_fileops_beside_the_kernel():
    text = (_REPO_ROOT / "docker" / "Dockerfile.sandbox").read_text()
    kernel_line = "COPY backend/app/services/sandbox/kernel.py /app/kernel.py"
    fileops_line = "COPY backend/app/services/sandbox/fileops /app/fileops"
    assert kernel_line in text
    assert fileops_line in text
    assert text.index(fileops_line) > text.index(kernel_line)


def test_requirements_file_is_fully_pinned():
    import re

    from packaging.version import Version

    lines = [
        line.strip()
        for line in (_REPO_ROOT / "docker" / "sandbox-requirements.txt").read_text().splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines
    pins = {}
    for line in lines:
        assert re.match(r"^[A-Za-z0-9_.-]+==[^=\s]+$", line), line
        name, version = line.split("==")
        pins[name.lower()] = version
    for name in ("reportlab", "pillow", "pypdfium2", "pdfplumber", "python-pptx", "defusedxml"):
        assert name in pins, name
    assert Version(pins["reportlab"]) >= Version("5.1.0")
