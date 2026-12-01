"""`SandboxSession.run_office`: one locked prepare, exec and finish sequence.

A `RecordingBackend` answers kernel jobs with the real file operations on a temp
directory and records `exec_as` calls, so the sequence is tested without a container.
"""

import os
import threading
import time

import pytest

from app.services.sandbox import office
from app.services.sandbox.backends import ExecOutcome, SandboxConfig
from app.services.sandbox.errors import ErrorKind, SandboxError
from app.services.sandbox.fileops import dispatch as fileops
from app.services.sandbox.fileops.state import RunState
from app.services.sandbox.protocol import KernelResponse
from app.services.sandbox.session import FileOpResult, SandboxSession
from unit_tests.office_helpers import build_zip, make_xlsx_formulas, ole_bytes


class RecordingBackend:
    name = "fake"

    def __init__(self, tmp_path, outcome=None, delay=0.0):
        for name in ("data", "output", "work", "office"):
            (tmp_path / name).mkdir()
        self.state = RunState(
            str(tmp_path / "data"),
            str(tmp_path / "output"),
            str(tmp_path / "work"),
            persist_output=True,
            office_dir=str(tmp_path / "office"),
        )
        self.ops: list[str] = []
        self.exec_calls: list[dict] = []
        self.outcome = outcome  # None: success; an ExecOutcome or an exception to raise
        self.write_output = True
        self.delay = delay
        self.stale = False

    def start(self):
        pass

    def stop(self):
        pass

    def is_alive(self):
        return True

    def collect_outputs(self):
        return []

    def run(self, request, timeout):
        self.ops.append(f"{request.kind}:{request.tool_name}")
        if self.delay:
            time.sleep(self.delay)
        files = {"delta": {"added": [], "changed": [], "removed": []}, "delivered": [], "not_delivered": []}
        try:
            if self.stale:
                raise ValueError(f"unknown fileop {request.tool_name!r}")
            payload = fileops.dispatch(request.tool_name, request.tool_args, self.state)
        except ValueError as exc:
            return KernelResponse(
                status="error", error_type="ValueError", error_message=str(exc), files=files
            )
        return KernelResponse(status="ok", result=payload, files=files)

    def exec_as(self, uid, argv, timeout, env=None, *, workdir=None):
        self.ops.append("exec_as")
        self.exec_calls.append(
            {"uid": uid, "argv": argv, "timeout": timeout, "env": env, "workdir": workdir}
        )
        if self.delay:
            time.sleep(self.delay)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        if self.outcome is not None:
            return self.outcome
        request = office.parse_launcher_argv(argv)
        if self.write_output and request is not None:
            out = os.path.join(self.state.office_dir, request.job, "out")
            target = "pdf" if request.mode == "render_pdf" else request.target
            with open(os.path.join(out, f"input.{target}"), "wb") as handle:
                handle.write(make_xlsx_formulas())
        return ExecOutcome(0, b"", b"", False)


def make_session(tmp_path, **kwargs):
    config = SandboxConfig()
    session = SandboxSession(config=config, persist_output=True)
    backend = RecordingBackend(tmp_path, **kwargs)
    session._backend = backend
    session._started = True
    return session, backend, config


def put(backend, name, data):
    with open(os.path.join(backend.state.output_dir, name), "wb") as handle:
        handle.write(data)


def test_recalculate_sequence(tmp_path):
    session, backend, config = make_session(tmp_path)
    put(backend, "input.xlsx", make_xlsx_formulas())
    result = session.run_office("recalculate", {"path": "input.xlsx"})
    assert result.ok, result.text
    assert backend.ops == ["fileop:office_prepare", "exec_as", "fileop:office_finish"]
    call = backend.exec_calls[0]
    assert call["uid"] == 10001
    job = office.parse_launcher_argv(call["argv"]).job
    assert call["argv"] == office.launcher_argv(
        job, "recalculate", source="input.xlsx", target="xlsx",
        confinement=config.office_confinement,
    )
    assert call["timeout"] == config.office_timeout_seconds
    assert call["workdir"] == "/app/office"
    assert os.listdir(backend.state.office_dir) == []


def test_refusal_never_execs(tmp_path):
    session, backend, _ = make_session(tmp_path)
    put(backend, "locked.xlsx", ole_bytes(encrypted=True))
    result = session.run_office("recalculate", {"path": "locked.xlsx"})
    assert result.ok is False
    assert "encrypted" in result.text
    assert backend.ops == ["fileop:office_prepare"]
    assert result.error is None


@pytest.mark.parametrize(
    "outcome,kind",
    [
        (ExecOutcome(137, b"", b"", True), "timeout"),
        (ExecOutcome(78, b"", b"", False), "container_error"),
        (ExecOutcome(79, b"", b"", False), "code_error"),
        (ExecOutcome(1, b"", b"", False), "code_error"),
        (SandboxError(ErrorKind.BACKEND_UNAVAILABLE, "no office here"), "backend_unavailable"),
    ],
    ids=["timed_out", "78", "79", "1", "raised"],
)
def test_failure_paths_clean_up(tmp_path, outcome, kind):
    session, backend, _ = make_session(tmp_path, outcome=outcome)
    put(backend, "input.xlsx", make_xlsx_formulas())
    result = session.run_office("recalculate", {"path": "input.xlsx"})
    assert result.ok is False
    assert result.error is not None and result.error.kind == kind
    assert type(result.error.kind) is str  # never an enum member: it prints as "ErrorKind.X"
    assert backend.ops == ["fileop:office_prepare", "exec_as", "fileop:office_cleanup"]
    assert os.listdir(backend.state.office_dir) == []


def test_text_only_render_starts_nothing(tmp_path):
    session, backend, _ = make_session(tmp_path)
    put(backend, "input.xlsx", make_xlsx_formulas())
    result = session.run_office("render", {"path": "input.xlsx", "images": False})
    assert result.ok is True
    assert result.text
    assert backend.exec_calls == []
    assert backend.ops == ["fileop:office_prepare"]


def test_the_lock_is_held_for_the_whole_sequence(tmp_path):
    session, backend, _ = make_session(tmp_path, delay=0.02)
    put(backend, "input.xlsx", make_xlsx_formulas())
    threads = [
        threading.Thread(target=session.run_office, args=("recalculate", {"path": "input.xlsx"}))
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    prepares = [i for i, op in enumerate(backend.ops) if op == "fileop:office_prepare"]
    assert len(prepares) == 2
    for start in prepares:
        window = backend.ops[start : start + 3]
        assert window[1] == "exec_as"
        assert window[2] in ("fileop:office_finish", "fileop:office_cleanup")


def test_unknown_fileop_means_a_stale_image(tmp_path):
    session, backend, _ = make_session(tmp_path)
    backend.stale = True
    put(backend, "input.xlsx", make_xlsx_formulas())
    result = session.run_office("recalculate", {"path": "input.xlsx"})
    assert result.ok is False
    assert result.error is not None and result.error.kind == "container_error"
    assert "docker/office/build.sh" in result.error.message
    assert backend.exec_calls == []


def test_execute_fileop_fills_extra(tmp_path):
    session, backend, _ = make_session(tmp_path)
    put(backend, "input.xlsx", make_xlsx_formulas())
    with_office = session.execute_fileop(
        "office_prepare", {"mode": "recalculate", "path": "input.xlsx"}
    )
    assert isinstance(with_office, FileOpResult)
    assert with_office.extra["office"]["mode"] == "recalculate"
    session.execute_fileop("office_cleanup", {"job": with_office.extra["office"]["job"]})
    without = session.execute_fileop("list", {})
    assert without.extra == {}


def test_missing_image_surfaces_as_a_tool_error_with_the_build_command(tmp_path):
    class Broken:
        def __init__(self, spec):
            raise AssertionError  # pragma: no cover

    session = SandboxSession(config=SandboxConfig(), persist_output=True)
    message = "image mokinjay-sandbox-office is missing; run docker/office/build.sh 1 ..."

    def fail():
        raise SandboxError(ErrorKind.IMAGE_MISSING, message)

    session._start = fail  # the backend's start refuses
    result = session.run_office("recalculate", {"path": "input.xlsx"})
    assert result.ok is False
    assert result.error is not None and result.error.kind == "image_missing"
    assert result.error.message == message
