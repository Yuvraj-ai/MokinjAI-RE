"""Host side of the office tools: what runs LibreOffice, and how its exit is read.

The host never builds a free-form command for the office uid. It builds the launcher's
argument list here, and the same module parses a list back (the Instabox daemon uses
that to refuse anything that is not exactly a launcher call).
"""

import re
from dataclasses import dataclass

from app.services.sandbox.backends import ExecOutcome
from app.services.sandbox.errors import ErrorInfo, ErrorKind

OFFICE_UID = 10001
LAUNCHER_PATH = "/app/lo_launch.py"
PYTHON_PATH = "/usr/local/bin/python"
OFFICE_ROOT = "/app/office"

EXIT_USAGE = 64
EXIT_CONFINEMENT_UNAVAILABLE = 78
EXIT_UNSAFE_JOB = 79
EXIT_NO_OUTPUT = 80

MODE_TARGETS = {
    "recalculate": ("xlsx", "ods"),
    "convert": ("docx", "xlsx", "pptx"),
    "render_pdf": ("pdf",),
}
CONFINEMENTS = ("enforce", "required", "off")

_JOB_RE = re.compile(r"^[0-9a-f]{16}$")
_SOURCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]*$")
_STDERR_TAIL = 500


@dataclass(frozen=True)
class OfficeRequest:
    job: str
    mode: str
    source: str
    target: str
    confinement: str


def launcher_argv(
    job: str, mode: str, *, source: str, target: str, confinement: str
) -> list[str]:
    return [
        PYTHON_PATH, LAUNCHER_PATH,
        "--job", job, "--mode", mode, "--source", source,
        "--target", target, "--confinement", confinement,
    ]


def parse_launcher_argv(argv: list[str]) -> OfficeRequest | None:
    """The request an argument list encodes, or `None` if it is anything else."""
    if len(argv) != 12 or argv[0] != PYTHON_PATH or argv[1] != LAUNCHER_PATH:
        return None
    flags = argv[2::2]
    if flags != ["--job", "--mode", "--source", "--target", "--confinement"]:
        return None
    job, mode, source, target, confinement = argv[3::2]
    if not _JOB_RE.match(job):
        return None
    if mode not in MODE_TARGETS or target not in MODE_TARGETS[mode]:
        return None
    if (
        not _SOURCE_RE.match(source)
        or source in (".", "..")
        or ".." in source
        or "/" in source
    ):
        return None
    if confinement not in CONFINEMENTS:
        return None
    return OfficeRequest(job, mode, source, target, confinement)


def classify_outcome(outcome: ExecOutcome) -> ErrorInfo | None:
    """`None` for success, otherwise the classified failure of a launcher run."""
    code = outcome.exit_code
    tail = outcome.stderr.decode("utf-8", errors="replace")[-_STDERR_TAIL:] or None
    if outcome.timed_out or code in (124, 137, 143):
        return ErrorInfo(ErrorKind.TIMEOUT.value, "LibreOffice timed out", tail)
    if code == 0:
        return None
    if code == EXIT_CONFINEMENT_UNAVAILABLE:
        return ErrorInfo(
            ErrorKind.CONTAINER_ERROR.value, "office confinement unavailable on this host", tail
        )
    if code == EXIT_UNSAFE_JOB:
        return ErrorInfo(ErrorKind.CODE_ERROR.value, "unsafe job directory", tail)
    if code == EXIT_NO_OUTPUT:
        return ErrorInfo(ErrorKind.CODE_ERROR.value, "LibreOffice produced no output", tail)
    if code > 128:
        return ErrorInfo(
            ErrorKind.CODE_ERROR.value, f"LibreOffice was killed by signal {code - 128}", tail
        )
    return ErrorInfo(ErrorKind.CODE_ERROR.value, f"LibreOffice failed (exit {code})", tail)
