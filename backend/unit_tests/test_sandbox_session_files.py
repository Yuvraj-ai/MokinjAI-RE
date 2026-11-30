"""The session's file-tool surface: fileops, persist mode, loss tracking, collection.

A scripted fake backend stands in for the container, as in test_sandbox_session.py.
"""

import logging

import pytest

from app.logging import logger as app_logger
from app.services.sandbox import session as session_module
from app.services.sandbox.backends import SandboxConfig
from app.services.sandbox.errors import ErrorInfo, ErrorKind, SandboxError
from app.services.sandbox.protocol import KernelResponse
from app.services.sandbox.session import (
    FILEOP_TIMEOUT_S,
    UNSUPPORTED_PERSIST_MESSAGE,
    ExecResult,
    FileOpResult,
    RunOutputs,
    SandboxSession,
)

EMPTY_DELTA = {"added": [], "changed": [], "removed": []}


def entry(name):
    return {"name": name, "size": 1, "sha256": None, "mime_type": "text/plain"}


def files_field(*names, not_delivered=None):
    return {
        "delta": {"added": list(names), "changed": [], "removed": []},
        "delivered": [entry(n) for n in names],
        "not_delivered": not_delivered or [],
    }


def ok(files=None, result=None):
    return KernelResponse(status="ok", stdout="out", result=result, files=files)


class ScriptedBackend:
    name = "fake"

    def __init__(self, script=()):
        self.script = list(script)
        self.requests = []
        self.alive = True
        self.collected = [("a.txt", b"hi")]
        self.collect_calls = 0

    def start(self):
        pass

    def stop(self):
        pass

    def is_alive(self):
        return self.alive

    def run(self, request, timeout):
        self.requests.append(request)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def collect_outputs(self):
        self.collect_calls += 1
        return list(self.collected)


@pytest.fixture
def make(monkeypatch):
    captured = {}

    def factory(script=(), persist=True):
        backend = ScriptedBackend(script)

        def select(config):
            def build(spec):
                captured["spec"] = spec
                return backend

            return build

        monkeypatch.setattr(session_module, "select_backend", select)
        session = SandboxSession(config=SandboxConfig(backend="subprocess"), persist_output=persist)
        return session, backend, captured

    return factory


@pytest.fixture
def app_log(caplog):
    app_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO)
    yield caplog
    app_logger.removeHandler(caplog.handler)


def test_execute_fileop_builds_a_fileop_request(make):
    session, backend, _ = make([ok(files_field(), result={"ok": True, "text": "1\thi", "images": [{"k": 1}]})])

    result = session.execute_fileop("read", {"path": "a"})

    request = backend.requests[0]
    assert (request.kind, request.tool_name, request.tool_args, request.timeout) == (
        "fileop", "read", {"path": "a"}, FILEOP_TIMEOUT_S,
    )
    assert isinstance(result, FileOpResult)
    assert result.ok is True and result.text == "1\thi" and result.images == [{"k": 1}]
    assert result.error is None


def test_execute_fileop_maps_a_sandbox_error_without_raising(make):
    session, _, _ = make([SandboxError(ErrorKind.CONTAINER_ERROR, "gone")])

    result = session.execute_fileop("read", {"path": "a"})

    assert result.ok is False
    assert result.error.kind == "container_error"


def test_persist_mode_does_not_collect_per_call(make):
    session, backend, _ = make([ok(files_field("a.txt"))])

    result = session.execute_python("print(1)")

    assert backend.collect_calls == 0
    assert result.generated_files == []
    assert result.delta["added"] == ["a.txt"]
    assert [d["name"] for d in result.delivered] == ["a.txt"]


def test_legacy_mode_still_collects_per_call(make):
    session, backend, _ = make([ok()], persist=False)

    result = session.execute_python("print(1)")

    assert backend.collect_calls == 1
    assert [f.name for f in result.generated_files] == ["a.txt"]
    assert result.delta is None


def test_persist_flag_reaches_the_spec(make):
    session, _, captured = make([ok(files_field())])
    session.execute_python("1")
    assert captured["spec"].persist_output is True
    assert session.persist_output is True

    session2, _, captured2 = make([ok()], persist=False)
    session2.execute_python("1")
    assert captured2["spec"].persist_output is False


def test_announced_names_track_the_last_delivered_list(make):
    session, _, _ = make([
        ok(files_field("a", "b")),
        ok(files_field("a")),
        SandboxError(ErrorKind.CONTAINER_ERROR, "gone"),
    ])
    session.execute_python("1")
    session.execute_python("2")
    session.execute_python("3")

    assert session.collect_run_outputs().lost == ["a"]


@pytest.mark.parametrize("kind", ["container_error", "resource_limit", "timeout"])
def test_raised_sandbox_error_sets_lost(make, kind):
    session, _, _ = make([ok(files_field("a", "b")), SandboxError(kind, "x")])
    session.execute_python("1")
    session.execute_python("2")

    outputs = session.collect_run_outputs()

    assert outputs.files == []
    assert outputs.lost == ["a", "b"]


def test_backend_unavailable_does_not_set_lost(make):
    session, _, _ = make([ok(files_field("a")), SandboxError(ErrorKind.BACKEND_UNAVAILABLE, "x")])
    session.execute_python("1")
    session.execute_python("2")

    outputs = session.collect_run_outputs()

    assert outputs.lost == []
    assert [f.name for f in outputs.files] == ["a.txt"]


def test_kernel_reported_timeout_does_not_set_lost(make):
    session, backend, _ = make([
        KernelResponse(status="timeout", error_message="slow", files=files_field("a")),
    ])

    result = session.execute_python("while True: pass")
    outputs = session.collect_run_outputs()

    assert result.error.kind == "timeout"
    assert outputs.lost == []
    assert [f.name for f in outputs.files] == ["a.txt"]


def test_persist_session_rejects_a_kernel_without_files_support(make):
    session, backend, _ = make([ok(files=None)])

    first = session.execute_python("1")
    second = session.execute_python("2")

    assert first.error == ErrorInfo("container_error", UNSUPPORTED_PERSIST_MESSAGE)
    assert second.error == ErrorInfo("container_error", UNSUPPORTED_PERSIST_MESSAGE)
    assert len(backend.requests) == 1


def test_a_reply_without_files_is_normal_when_persist_is_off(make):
    session, _, _ = make([ok(files=None)], persist=False)

    assert session.execute_python("1").error is None


def test_dead_backend_at_collection_time_is_loss(make):
    session, backend, _ = make([ok(files_field("a"))])
    session.execute_python("1")
    backend.alive = False

    outputs = session.collect_run_outputs()

    assert outputs.files == [] and outputs.lost == ["a"]


def test_collect_run_outputs_returns_valid_files_when_alive(make):
    session, _, _ = make([ok(files_field("a"))])
    session.execute_python("1")

    outputs = session.collect_run_outputs()

    assert isinstance(outputs, RunOutputs)
    assert [(f.name, f.data) for f in outputs.files] == [("a.txt", b"hi")]
    assert outputs.lost == []


def test_collect_run_outputs_is_safe_before_start_and_after_close(make):
    session, _, _ = make([ok(files_field("a"))])
    assert session.collect_run_outputs() == RunOutputs([], [])

    session.execute_python("1")
    session.close()
    assert session.collect_run_outputs() == RunOutputs([], [])


def test_user_tool_in_persist_mode_reports_files(make):
    from app.services.sandbox import InMemoryToolSource

    session, backend, _ = make([ok(files_field("t"), result="done")])
    session._tools = InMemoryToolSource({"t": "def t():\n    return 1\n"})

    result = session.execute_tool("t", {})

    assert result.result == "done"
    assert backend.collect_calls == 0
    assert result.delta["added"] == ["t"]
    assert [d["name"] for d in result.delivered] == ["t"]


def test_not_delivered_entries_are_logged_at_info(make, app_log):
    nd = [{"name": "x.xlsx", "reason": "invalid_format"}]
    session, _, _ = make([
        ok(files_field(not_delivered=nd)),
        ok(files_field(not_delivered=nd), result={"ok": True, "text": "t", "images": []}),
    ])

    session.execute_python("1")
    session.execute_fileop("write", {"path": "x.xlsx"})

    records = [r for r in app_log.records if r.levelno == logging.INFO and "x.xlsx" in r.getMessage()]
    assert len(records) == 2
    assert all("invalid_format" in r.getMessage() for r in records)


def test_path_escape_is_logged_at_warning(make, app_log):
    session, _, _ = make([
        ok(files_field(), result={"ok": False, "text": "path must be inside the sandbox: ../x", "images": []}),
    ])

    session.execute_fileop("read", {"path": "../x"})

    warnings = [r for r in app_log.records if r.levelno == logging.WARNING and "inside the sandbox" in r.getMessage()]
    assert len(warnings) == 1
