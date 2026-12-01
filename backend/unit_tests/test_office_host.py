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
