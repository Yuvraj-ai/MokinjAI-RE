"""Package-lock checker behind the office image stop rule (spec R2)."""

from __future__ import annotations

import io

import pytest

from unit_tests.office_helpers import load_package_lock

pl = load_package_lock()

EXTRAS = (
    "uno-libs-private ure iso-codes fontconfig fontconfig-config gnupg "
    "gnupg-l10n gpg gpg-agent gpgconf gpgsm dirmngr pinentry-curses procps "
    "sensible-utils ucf x11-common"
).split()


def clean_names(total: int = 190) -> list[str]:
    names = list(EXTRAS)
    names += ["libreoffice-calc", "libreoffice-core", "fonts-liberation"]
    names += [f"coinor-libfoo{i}" for i in range(3)]
    i = 0
    while len(names) < total:
        names.append(f"libthing{i}")
        i += 1
    return names


def simulation(names) -> str:
    return "\n".join(f"Inst {n} (1.0 Debian:stable [amd64])" for n in names)


def run_cli(monkeypatch, argv, stdin_text):
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin_text))
    return pl.main(argv)


def test_parse_simulation_reads_only_inst_lines():
    text = (
        "Inst libfoo (1 Debian [amd64])\n"
        "Conf libfoo (1 Debian [amd64])\n"
        "Remv bar (1 Debian [amd64])\n"
        "Inst libold [1.0] (2.0 Debian [amd64])\n"
    )
    assert pl.parse_simulation(text) == ["libfoo"]


def test_generation_accepts_a_clean_closure():
    findings = pl.check_generation(clean_names())
    assert findings.ok is True


def test_generation_flags_java():
    names = clean_names() + ["default-jre-headless", "libreoffice-java-common"]
    findings = pl.check_generation(names)
    assert sorted(findings.java) == ["default-jre-headless", "libreoffice-java-common"]
    assert findings.ok is False


def test_generation_flags_python_uno():
    findings = pl.check_generation(clean_names() + ["python3-uno"])
    assert "python3-uno" in findings.java


def test_generation_flags_unknown_name():
    findings = pl.check_generation(clean_names() + ["curl"])
    assert findings.unexpected == ["curl"]
    assert findings.ok is False


@pytest.mark.parametrize("total", [100, 300])
def test_generation_flags_count_outside_range(total):
    findings = pl.check_generation(clean_names(total))
    assert findings.count_ok is False
    assert findings.ok is False


def test_against_lock_extra_and_missing():
    findings = pl.check_against_lock({"a", "c"}, {"a", "b"})
    assert findings.extra == ["c"]
    assert findings.missing == ["b"]
    assert findings.ok is False
    assert pl.check_against_lock({"a", "b"}, {"a", "b"}).ok is True


def test_against_lock_flags_java_even_if_locked():
    lock = {"libfoo", "libreoffice-java-common"}
    findings = pl.check_against_lock(set(lock), lock)
    assert findings.java == ["libreoffice-java-common"]
    assert findings.ok is False


def test_cli_generate_writes_the_lock_only_when_clean(monkeypatch, tmp_path):
    out = tmp_path / "lock"
    names = clean_names()
    assert run_cli(monkeypatch, ["generate", "--write", str(out)], simulation(names)) == 0
    assert out.read_text().splitlines() == sorted(set(names))

    bad = tmp_path / "bad"
    code = run_cli(
        monkeypatch,
        ["generate", "--write", str(bad)],
        simulation(names + ["default-jre-headless"]),
    )
    assert code == 3
    assert not bad.exists()


def test_cli_verify_installed_subtracts_the_before_list(monkeypatch, tmp_path):
    names = clean_names()
    lock = tmp_path / "lock"
    lock.write_text("\n".join(sorted(names)) + "\n")
    before = tmp_path / "before"
    before.write_text("bash\ncoreutils\n")
    installed = "\n".join(["bash", "coreutils", *names]) + "\n"
    argv = ["verify-installed", str(lock), "--before", str(before)]
    assert run_cli(monkeypatch, argv, installed) == 0
    assert run_cli(monkeypatch, argv, installed + "curl\n") == 3


def test_committed_lock_is_sorted_unique_and_clean():
    from pathlib import Path

    path = Path(pl.__file__).resolve().parents[1] / "office-packages.lock"
    lines = path.read_text().splitlines()
    assert lines == sorted(set(lines))
    assert not [n for n in lines if pl.DENY.search(n)]
    assert pl.check_generation(lines).ok is True
