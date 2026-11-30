"""Package-lock checker behind the office image stop rule (stdlib only).

The office image installs LibreOffice from Debian. This module checks the
package closure so that Java, python-uno or any package outside the expected
set is caught before it lands in the image (spec R2).

Sub-commands (simulation or package lists arrive on stdin):
  generate [--write PATH]            first generation of the lock
  verify-simulation LOCK             `apt-get install -s` output against the lock
  verify-installed LOCK --before F   `dpkg-query -W -f '${Package}\\n'` output
                                     minus the names in F against the lock
Exit codes: 0 clean, 3 findings.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field

DENY = re.compile(
    r"java|jre|jdk|libreoffice-java|ure-java|python3|script-provider|uno-?python",
    re.I,
)

_EXPLICIT = (
    "uno-libs-private ure iso-codes fontconfig fontconfig-config gnupg "
    "gnupg-l10n gpg gpg-agent gpgconf gpgsm dirmngr pinentry-curses procps "
    "sensible-utils ucf x11-common"
).split()

EXPECTED_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"^lib"),
    re.compile(r"^fonts-"),
    re.compile(r"^libreoffice-"),
    re.compile(r"^coinor-"),
    *(re.compile(rf"^{re.escape(name)}$") for name in _EXPLICIT),
)

COUNT_RANGE = (150, 230)

# `Inst <name> (<new version> ...)` is a fresh install. An upgrade line reads
# `Inst <name> [<old>] (<new> ...)` and does not match (spec R2).
_INST = re.compile(r"^Inst (\S+) \(")


def parse_simulation(text: str) -> list[str]:
    """Package names from the `Inst <name> (` lines of `apt-get install -s`."""
    names: list[str] = []
    for line in text.splitlines():
        match = _INST.match(line)
        if match:
            names.append(match.group(1))
    return names


@dataclass
class Findings:
    java: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)
    count_ok: bool = True
    extra: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (
            self.java
            or self.unexpected
            or self.extra
            or self.missing
            or not self.count_ok
        )


def _deny(names) -> list[str]:
    return sorted(n for n in names if DENY.search(n))


def check_generation(names) -> Findings:
    unique = sorted(set(names))
    findings = Findings()
    findings.java = _deny(unique)
    findings.unexpected = sorted(
        n
        for n in unique
        if n not in findings.java and not any(p.search(n) for p in EXPECTED_PATTERNS)
    )
    findings.count_ok = COUNT_RANGE[0] <= len(unique) <= COUNT_RANGE[1]
    return findings


def check_against_lock(names, lock) -> Findings:
    names_set, lock_set = set(names), set(lock)
    findings = Findings()
    findings.java = _deny(names_set | lock_set)
    findings.extra = sorted(names_set - lock_set)
    findings.missing = sorted(lock_set - names_set)
    return findings


def _read_lines(path: str) -> list[str]:
    with open(path, encoding="utf-8") as handle:
        return [line.strip() for line in handle if line.strip()]


def _report(findings: Findings, names: list[str]) -> None:
    print(f"{len(set(names))} packages")
    for label in ("java", "unexpected", "extra", "missing"):
        values = getattr(findings, label)
        if values:
            print(f"FINDING {label}: {' '.join(values)}", file=sys.stderr)
    if not findings.count_ok:
        print(
            f"FINDING count: {len(set(names))} outside {COUNT_RANGE}", file=sys.stderr
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="package_lock")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--write")
    ver_sim = sub.add_parser("verify-simulation")
    ver_sim.add_argument("lock")
    ver_inst = sub.add_parser("verify-installed")
    ver_inst.add_argument("lock")
    ver_inst.add_argument("--before", required=True)
    args = parser.parse_args(argv)

    stdin = sys.stdin.read()
    if args.command == "generate":
        names = sorted(set(parse_simulation(stdin)))
        findings = check_generation(names)
        print("\n".join(names))
        _report(findings, names)
        if not findings.ok:
            return 3
        if args.write:
            with open(args.write, "w", encoding="utf-8") as handle:
                handle.write("\n".join(names) + "\n")
        return 0

    lock = _read_lines(args.lock)
    if args.command == "verify-simulation":
        names = parse_simulation(stdin)
    else:
        before = set(_read_lines(args.before))
        names = [
            n for n in (s.strip() for s in stdin.splitlines()) if n and n not in before
        ]
    findings = check_against_lock(names, lock)
    _report(findings, names)
    return 0 if findings.ok else 3


if __name__ == "__main__":
    sys.exit(main())
