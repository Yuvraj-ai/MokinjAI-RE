"""The office image's contents, against a real daemon.

Needs the image: `bash docker/office/build.sh 1` from the repository root. Run:

    newgrp docker -c "cd backend && MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_office_image_docker.py -q -m docker"
"""

from __future__ import annotations

import re
import subprocess

import pytest

from unit_tests.office_helpers import REPO, load_package_lock

pytestmark = pytest.mark.docker

IMAGE = "mokinjay-sandbox-office:1"
BUILD_HINT = "build the image first: bash docker/office/build.sh 1"


def run(*args, timeout=120):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def in_image(*command, user=None, env=None):
    args = ["docker", "run", "--rm", "--network", "none", "--entrypoint", command[0]]
    if user:
        args += ["--user", user, "--tmpfs", "/tmp"]
    for key, value in (env or {}).items():
        args += ["-e", f"{key}={value}"]
    args.append(IMAGE)
    args += list(command[1:])
    return run(*args)


@pytest.fixture(scope="module", autouse=True)
def image_exists():
    if run("docker", "image", "inspect", IMAGE).returncode != 0:
        pytest.fail(f"{IMAGE} is missing; {BUILD_HINT}")


def test_baked_files_match_the_worktree():
    """First on purpose: a stale image fails here, not somewhere confusing."""
    import hashlib

    from unit_tests.office_helpers import OFFICE_DIR

    backend = REPO / "backend" / "app" / "services" / "sandbox"
    pairs = [(OFFICE_DIR / "lo_launch.py", "/app/lo_launch.py"), (backend / "kernel.py", "/app/kernel.py")]
    for path in sorted((backend / "fileops").rglob("*.py")):
        pairs.append((path, f"/app/fileops/{path.relative_to(backend / 'fileops')}"))
    script = "import hashlib,sys\nfor p in sys.argv[1:]: print(p, hashlib.sha256(open(p,'rb').read()).hexdigest())"
    out = in_image("python", "-c", script, *[target for _, target in pairs])
    assert out.returncode == 0, out.stderr
    got = dict(line.split() for line in out.stdout.splitlines())
    for source, target in pairs:
        want = hashlib.sha256(source.read_bytes()).hexdigest()
        assert got.get(target) == want, f"{target}: the office image is stale; run: bash docker/office/build.sh 1"


def test_image_has_the_lo_user_and_the_launcher():
    out = in_image("sh", "-c", "getent passwd 10001; stat -c '%U %a' /app/lo_launch.py")
    assert out.returncode == 0, out.stderr
    passwd, mode = out.stdout.strip().splitlines()
    assert passwd.startswith("lo:")
    owner, perms = mode.split()
    assert owner == "root"
    assert int(perms[-1]) >= 4  # readable by others


def test_var_tmp_points_at_the_launcher_pipe_dir():
    """LibreOffice's OSL pipe ignores TMPDIR and needs a writable /tmp or /var/tmp."""
    out = in_image("readlink", "/var/tmp")
    assert out.stdout.strip() == "/app/office/.lo-pipe"


def installed_version():
    out = in_image("dpkg-query", "-W", "-f", "${Version}", "libreoffice-core")
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_image_has_both_tags_and_the_version_label():
    version = installed_version()
    label = run("docker", "image", "inspect", IMAGE, "--format",
                '{{ index .Config.Labels "org.mokinjay.libreoffice-version" }}')
    assert label.stdout.strip() == version
    from unit_tests.office_helpers import load_module, OFFICE_DIR
    tag = load_module(OFFICE_DIR / "image_tag.py", "office_image_tag").image_tag(version, 1)
    first = run("docker", "image", "inspect", IMAGE, "--format", "{{.Id}}").stdout.strip()
    second = run("docker", "image", "inspect", f"mokinjay-sandbox-office:{tag}", "--format", "{{.Id}}")
    assert second.returncode == 0, second.stderr
    assert second.stdout.strip() == first


def test_installed_packages_cover_the_lock_and_no_java():
    lock_module = load_package_lock()
    lock = {line for line in (REPO / "docker" / "office-packages.lock").read_text().split() if line}
    out = in_image("dpkg-query", "-W", "-f", "${Package}\n")
    installed = set(out.stdout.split())
    assert lock <= installed
    assert [name for name in installed if lock_module.DENY.search(name)] == []
    assert in_image("which", "java").returncode != 0


def _normalise(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def test_pip_freeze_matches_the_pinned_requirements():
    pinned = {}
    for line in (REPO / "docker" / "sandbox-requirements.txt").read_text().splitlines():
        line = line.split("#")[0].strip()
        if "==" in line:
            name, version = line.split("==", 1)
            pinned[_normalise(name.split("[")[0])] = version.strip()
    out = in_image("python", "-m", "pip", "freeze")
    frozen = {}
    for line in out.stdout.splitlines():
        if "==" in line:
            name, version = line.split("==", 1)
            frozen[_normalise(name)] = version.strip()
    for name, version in pinned.items():
        assert frozen.get(name) == version, name
    assert "reportlab" in pinned


def test_soffice_version_runs_as_uid_10001():
    out = in_image("soffice", "--headless", "--version", user="10001:10001", env={"HOME": "/tmp"})
    assert out.returncode == 0, out.stderr
    major_minor = ".".join(installed_version().split(":")[-1].split(".")[:2])
    assert f"LibreOffice {major_minor}" in out.stdout


def test_base_libraries_import():
    code = "import pandas, openpyxl, docx, pptx, pypdf, pypdfium2, reportlab, PIL"
    out = in_image("python", "-c", code)
    assert out.returncode == 0, out.stderr


def test_kernel_and_fileops_are_baked():
    out = in_image("sh", "-c", "test -f /app/kernel.py && test -d /app/fileops && test -d /app/office")
    assert out.returncode == 0, out.stderr


def test_font_families_present():
    out = in_image("fc-list", ":", "family")
    families = out.stdout
    for family in ("Liberation", "Carlito", "DejaVu"):
        assert family in families, family


def test_dejavu_path_for_reportlab_exists():
    out = in_image("test", "-f", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    assert out.returncode == 0
