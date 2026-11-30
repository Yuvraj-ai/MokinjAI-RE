"""Persistent output, caps, container loss and manifest cost against the real image (area b).

Marked `docker`: needs the socket, the image `mokinjay-sandbox:1` rebuilt from this tree
(`docker build -f docker/Dockerfile.sandbox -t mokinjay-sandbox:1 .`) and
MOKINJAY_SANDBOX_DOCKER=1. Run:

    newgrp docker -c "cd backend && MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_file_tools_docker.py -q -m docker -s"

Each measurement is printed (use -s) and asserted against its stated bound.
"""

import contextlib
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from app.services.sandbox.backends import SandboxConfig
from app.services.sandbox.session import UNSUPPORTED_PERSIST_MESSAGE, SandboxSession

pytestmark = pytest.mark.docker

MIB = 1024 * 1024
REPO_ROOT = Path(__file__).resolve().parents[2]
BASE_SHA = "de3f384"


@contextlib.contextmanager
def persist_session(**config):
    session = SandboxSession(config=SandboxConfig(backend="docker", **config).with_persisted_output(), persist_output=True)
    try:
        session.start()
        yield session
    finally:
        session.close()


def container_of(session):
    return session._backend._container_id


def exec_in(session, *argv, timeout=60) -> str:
    result = subprocess.run(
        ["docker", "exec", container_of(session), *argv], capture_output=True, text=True, timeout=timeout
    )
    return result.stdout + result.stderr


def kernel_hwm_kb(session) -> int:
    """VmHWM of the kernel process (PID 1's python child) read through docker exec."""
    out = exec_in(
        session,
        "python",
        "-c",
        "import os\n"
        "for pid in os.listdir('/proc'):\n"
        "    if pid.isdigit():\n"
        "        try:\n"
        "            cmd = open(f'/proc/{pid}/cmdline').read()\n"
        "            if 'kernel.py' in cmd:\n"
        "                for line in open(f'/proc/{pid}/status'):\n"
        "                    if line.startswith('VmHWM'):\n"
        "                        print(line.split()[1]); raise SystemExit\n"
        "        except OSError:\n"
        "            pass\n",
    )
    return int(out.strip().splitlines()[-1])


def names(entries) -> list[str]:
    return [entry["name"] for entry in entries]


def test_python_writes_output_under_noexec_nosuid_nodev_and_it_is_delivered():
    with persist_session() as session:
        result = session.execute_python(
            "open('/app/output/r.txt', 'w').write('hello')\n"
            "open('/app/output/run.sh', 'w').write('#!/bin/sh\\necho hi\\n')\n"
            "import os, shutil, stat\n"
            "os.chmod('/app/output/run.sh', 0o755)\n"
            "try:\n"
            "    import subprocess\n"
            "    subprocess.run(['/app/output/run.sh'], check=True)\n"
            "    print('RAN')\n"
            "except PermissionError:\n"
            "    print('PermissionError')\n"
            "except OSError as exc:\n"
            "    print(type(exc).__name__)\n"
            "print([l for l in open('/proc/mounts') if ' /app/output ' in l][0])\n"
        )
        assert result.error is None, result
        assert "r.txt" in names(result.delivered)
        assert "PermissionError" in result.stdout
        mount_line = result.stdout.strip().splitlines()[-1]
        for flag in ("noexec", "nosuid", "nodev"):
            assert flag in mount_line, mount_line


def test_output_survives_to_the_next_call_and_is_collected_once():
    with persist_session() as session:
        first = session.execute_python("open('/app/output/r.txt', 'w').write('one')")
        assert first.error is None
        second = session.execute_python("print(open('/app/output/r.txt').read())")
        assert second.stdout.strip() == "one"
        outputs = session.collect_run_outputs()
        assert [f.name for f in outputs.files] == ["r.txt"]
        assert outputs.files[0].data == b"one"
        assert outputs.lost == []


def test_layer_one_caps_in_a_real_container_by_count():
    with persist_session(output_max_files=5) as session:
        result = session.execute_python(
            "import time\n"
            "for i in range(8):\n"
            "    open(f'/app/output/f{i}.txt', 'w').write(str(i))\n"
            "    time.sleep(0.02)\n"
        )
        assert result.error is None
        assert len(result.not_delivered) == 3, result.not_delivered
        assert {e["reason"] for e in result.not_delivered} == {"output_cap_files"}
        listing = exec_in(session, "ls", "/app/work/rejected")
        for entry in result.not_delivered:
            assert entry["name"] in listing, (entry, listing)
        assert len(result.delivered) == 5


def test_layer_one_caps_in_a_real_container_by_bytes():
    with persist_session(output_max_total_bytes=3 * MIB) as session:
        result = session.execute_python(
            "import time\n"
            "for i in range(4):\n"
            "    open(f'/app/output/b{i}.txt', 'wb').write(b'x' * (2 * 1024 * 1024))\n"
            "    time.sleep(0.02)\n"
        )
        assert result.error is None
        assert len(result.delivered) == 1, result.delivered
        assert {e["reason"] for e in result.not_delivered} == {"output_cap_bytes"}
        assert len(result.not_delivered) == 3


def test_write_edit_stale_cycle_end_to_end():
    with persist_session() as session:
        wrote = session.execute_fileop("write", {"path": "note.txt", "content": "alpha beta\n"})
        assert wrote.ok, wrote.text
        read = session.execute_fileop("read", {"path": "note.txt"})
        assert read.ok, read.text
        rewrite = session.execute_python("open('/app/output/note.txt', 'w').write('alpha gamma\\n')")
        assert rewrite.error is None
        stale = session.execute_fileop(
            "edit", {"path": "note.txt", "old_string": "alpha", "new_string": "omega"}
        )
        assert not stale.ok
        assert "changed" in stale.text.lower() or "read" in stale.text.lower(), stale.text
        again = session.execute_fileop("read", {"path": "note.txt"})
        assert again.ok, again.text
        edited = session.execute_fileop(
            "edit", {"path": "note.txt", "old_string": "alpha", "new_string": "omega"}
        )
        assert edited.ok, edited.text
        assert "note.txt" in names(edited.delivered)
        outputs = session.collect_run_outputs()
        assert outputs.files[0].data == b"omega gamma\n"


def test_manifest_hashing_cost_near_the_cap():
    with persist_session() as session:
        idle_kb = kernel_hwm_kb(session)
        code = (
            "import os\n"
            "chunk = os.urandom(1024 * 1024)\n"
            "for i in range(50):\n"
            "    with open(f'/app/output/big{i}.bin', 'wb') as handle:\n"
            "        for _ in range(3 if i < 49 else 43):\n"
            "            handle.write(chunk)\n"
        )
        started = time.monotonic()
        first = session.execute_python(code, timeout=120)
        first_s = time.monotonic() - started
        assert first.error is None, first.error
        peak_kb = kernel_hwm_kb(session)
        started = time.monotonic()
        second = session.execute_python("print('noop')")
        second_s = time.monotonic() - started
        print(
            f"\nMEASURE manifest: 50 files ~190 MiB first call {first_s:.1f}s, no-change call {second_s:.2f}s, "
            f"VmHWM idle {idle_kb} kB, after {peak_kb} kB (grew {(peak_kb - idle_kb) / 1024:.1f} MiB)"
        )
        assert first_s < 60
        assert (peak_kb - idle_kb) < 64 * 1024
        assert second_s < 5


def test_validation_memory_for_a_large_docx():
    code = (
        "import os, zipfile\n"
        "ct = ('<?xml version=\"1.0\"?><Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">'\n"
        "      '<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>'\n"
        "      '<Default Extension=\"xml\" ContentType=\"application/xml\"/>'\n"
        "      '<Default Extension=\"bin\" ContentType=\"application/octet-stream\"/>'\n"
        "      '<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/></Types>')\n"
        "rels = ('<?xml version=\"1.0\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">'\n"
        "        '<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/></Relationships>')\n"
        "doc = ('<?xml version=\"1.0\"?><w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">'\n"
        "       '<w:body><w:p><w:r><w:t>big</w:t></w:r></w:p></w:body></w:document>')\n"
        "chunk = os.urandom(1024 * 1024)\n"
        "with zipfile.ZipFile('/app/output/big.docx', 'w', zipfile.ZIP_STORED) as z:\n"
        "    z.writestr('[Content_Types].xml', ct)\n"
        "    z.writestr('_rels/.rels', rels)\n"
        "    z.writestr('word/document.xml', doc)\n"
        "    with z.open('word/media/m.bin', 'w', force_zip64=True) as entry:\n"
        "        for _ in range(90):\n"
        "            entry.write(chunk)\n"
    )
    with persist_session() as session:
        before_kb = kernel_hwm_kb(session)
        started = time.monotonic()
        result = session.execute_python(code, timeout=120)
        elapsed = time.monotonic() - started
        after_kb = kernel_hwm_kb(session)
        print(
            f"\nMEASURE validation: ~90 MiB docx call {elapsed:.1f}s, VmHWM before {before_kb} kB, "
            f"after {after_kb} kB (grew {(after_kb - before_kb) / 1024:.1f} MiB); "
            f"delivered {result.delivered}, not delivered {result.not_delivered}"
        )
        assert result.error is None, result.error
        assert "big.docx" in names(result.delivered), (result.delivered, result.not_delivered, result.stderr)
        assert (after_kb - before_kb) < 128 * 1024


def test_output_tmpfs_margin_holds_at_the_cap():
    cap = 20 * MIB
    with persist_session(output_max_total_bytes=cap) as session:
        fill = session.execute_python(
            "import os\n"
            "open('/app/output/small.txt', 'w').write('x' * 1024)\n"
            f"open('/app/output/fill.bin', 'wb').write(b'y' * ({cap} - 1024))\n"
        )
        assert fill.error is None
        assert not fill.not_delivered, fill.not_delivered
        read = session.execute_fileop("read", {"path": "small.txt"})
        assert read.ok, read.text
        edit = session.execute_fileop(
            "edit", {"path": "small.txt", "old_string": "xx", "new_string": "zz", "replace_all": True}
        )
        free = exec_in(session, "df", "-k", "/app/output")
        print(f"\nMEASURE tmpfs margin at the cap: edit ok={edit.ok}; df /app/output:\n{free}")
        assert edit.ok, edit.text


def test_container_loss_reports_announced_files():
    with persist_session() as session:
        result = session.execute_python("open('/app/output/r.txt', 'w').write('x')")
        assert names(result.delivered) == ["r.txt"]
        subprocess.run(["docker", "kill", container_of(session)], capture_output=True, timeout=60)
        outputs = session.collect_run_outputs()
        assert outputs.files == []
        assert outputs.lost == ["r.txt"]


def test_fsize_limit_surfaces_as_a_python_error_not_a_crash():
    with persist_session(ulimit_fsize_bytes=2 * MIB) as session:
        failed = session.execute_python(
            "try:\n"
            "    open('/app/output/huge.bin', 'wb').write(b'x' * (8 * 1024 * 1024))\n"
            "except OSError as exc:\n"
            "    print('OSError', exc.errno)\n"
        )
        assert "OSError" in (failed.stdout + failed.stderr), failed
        after = session.execute_python("print('still alive')")
        assert after.error is None
        assert "still alive" in after.stdout


def test_old_image_is_refused_in_persist_mode():
    tag = "mokinjay-sandbox:fh-old"
    old_kernel = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "show", f"{BASE_SHA}:backend/app/services/sandbox/kernel.py"],
        capture_output=True,
        text=True,
    )
    if old_kernel.returncode != 0:
        pytest.skip(f"{BASE_SHA} is not reachable in this checkout")
    build_dir = Path(tempfile.mkdtemp(prefix="fh-old-"))
    try:
        (build_dir / "kernel.py").write_text(old_kernel.stdout)
        (build_dir / "Dockerfile").write_text("FROM mokinjay-sandbox:1\nCOPY kernel.py /app/kernel.py\n")
        built = subprocess.run(
            ["docker", "build", "-q", "-t", tag, str(build_dir)], capture_output=True, text=True, timeout=300
        )
        assert built.returncode == 0, built.stderr
        session = SandboxSession(config=SandboxConfig(backend="docker", image=tag), persist_output=True)
        try:
            result = session.execute_python("print('hi')")
            assert result.error is not None
            assert result.error.message == UNSUPPORTED_PERSIST_MESSAGE, result.error
        finally:
            session.close()
    finally:
        subprocess.run(["docker", "rmi", "-f", tag], capture_output=True, timeout=120)
        shutil.rmtree(build_dir, ignore_errors=True)
