"""File operations against the real sandbox image (area b).

Marked `docker`: skipped unless the socket is reachable, the image is built and
MOKINJAY_SANDBOX_DOCKER=1 is set. Rebuild the image after every `fileops` change
(`docker build -f docker/Dockerfile.sandbox -t mokinjay-sandbox:1 .`). Run:

    newgrp docker -c "cd backend && MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_fileops_docker.py -q -m docker"

Fixtures are always built inside the container (the venv has none of the Office
libraries): a `python` job writes them under /app/work/fx and the helper copies
the bytes into the host data directory, which the container mounts read-only.
"""

import base64
import contextlib
import dataclasses
import os
import re
import subprocess
import uuid

import pytest

from app.services.sandbox.backends import SandboxConfig
from app.services.sandbox.docker_backend import DockerBackend
from app.services.sandbox.protocol import JobRequest

pytestmark = pytest.mark.docker


@contextlib.contextmanager
def persist_backend(tmp_path):
    spec = SandboxConfig().container_spec(run_id=uuid.uuid4().hex[:8], host_root=str(tmp_path))
    spec = dataclasses.replace(spec, persist_output=True)
    (tmp_path / "data").mkdir(exist_ok=True)
    backend = DockerBackend(spec)
    backend.start()
    try:
        yield backend
    finally:
        backend.stop()


def run_python(backend, code, timeout=60):
    response = backend.run(JobRequest(kind="python", code=code, timeout=timeout), timeout=timeout + 15)
    assert response.status == "ok", (response.status, response.stderr, response.error_type, response.error_message)
    return response


def make_fixture(backend, name, code):
    """Run `code` in the container with `path` bound to a new file, then stage it as data/<name>."""
    prelude = f"import os\nos.makedirs('/app/work/fx', exist_ok=True)\npath = '/app/work/fx/{name}'\n"
    run_python(backend, prelude + code)
    reply = run_python(
        backend, f"import base64\nprint(base64.b64encode(open('/app/work/fx/{name}','rb').read()).decode())"
    )
    data = base64.b64decode(reply.stdout.strip())
    target = os.path.join(backend._spec.host_data_dir, name)
    with open(target, "wb") as handle:
        handle.write(data)
    os.chmod(target, 0o644)


def fileop(backend, op, timeout=30, **args):
    response = backend.run(
        JobRequest(kind="fileop", tool_name=op, tool_args=args, timeout=timeout), timeout=timeout + 15
    )
    assert response.status == "ok", (response.status, response.stderr, response.error_message)
    return response.result


def test_fileops_imports_through_the_allow_listed_environment(tmp_path):
    with persist_backend(tmp_path) as backend:
        printed = subprocess.run(
            [
                "docker", "exec", backend._container_id, "env", "-i", "PATH=/usr/local/bin:/usr/bin:/bin",
                "python", "-c", "import sys; sys.path.insert(0,'/app'); import fileops; print(fileops.__file__)",
            ],
            capture_output=True, text=True, timeout=60,
        )
        assert printed.stdout.strip() == "/app/fileops/__init__.py", printed.stderr
        assert fileop(backend, "list")["ok"] is True


XLSX_CODE = """
import openpyxl
wb = openpyxl.Workbook()
ws = wb.active
ws.title = 'Sheet1'
ws['A1'] = 'item'
ws['B1'] = 'qty'
ws['A2'] = 'apple'
ws['B2'] = 3
ws['B3'] = '=SUM(B2:B2)'
data = wb.create_sheet('Data')
data['A1'] = 'x'
data['B3'] = 7
wb.save(path)
"""

XLSX_WITH_CACHE_CODE = (
    XLSX_CODE
    + """
import zipfile, shutil
shutil.copy(path, path + '.src')
with zipfile.ZipFile(path + '.src') as src, zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as out:
    for item in src.infolist():
        body = src.read(item.filename)
        if item.filename == 'xl/worksheets/sheet1.xml':
            body = body.replace(b'<f>SUM(B2:B2)</f><v></v>', b'<f>SUM(B2:B2)</f><v>3</v>').replace(
                b'<f>SUM(B2:B2)</f><v />', b'<f>SUM(B2:B2)</f><v>3</v>')
        out.writestr(item, body)
"""
)


def test_xlsx_read_shows_formulas_and_cached_values(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "plain.xlsx", XLSX_CODE)
        make_fixture(backend, "cached.xlsx", XLSX_WITH_CACHE_CODE)
        plain = fileop(backend, "read", path="plain.xlsx")
        assert plain["ok"] is True, plain
        assert "B3 |  | =SUM(B2:B2)" in plain["text"]
        cached = fileop(backend, "read", path="cached.xlsx")
        assert "B3 | 3 | =SUM(B2:B2)" in cached["text"], cached["text"]
        other = fileop(backend, "read", path="plain.xlsx", sheet="Data")
        assert "sheet: Data" in other["text"] and "B3 | 7" in other["text"]
        windowed = fileop(backend, "read", path="plain.xlsx", range="A2:B2")
        assert "A2 | apple" in windowed["text"] and "A1 | item" not in windowed["text"]
        assert fileop(backend, "read", path="plain.xlsx", sheet="Nope")["ok"] is False


def test_xlsx_cell_window_respects_the_table_cell_cap(tmp_path):
    code = (
        "import openpyxl\nwb = openpyxl.Workbook()\nws = wb.active\n"
        "for r in range(1, 301):\n    for c in range(1, 27):\n        ws.cell(r, c, r * c)\nwb.save(path)\n"
    )
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "big.xlsx", code)
        out = fileop(backend, "read", path="big.xlsx", range="A1:Z300")
        cells = [line for line in out["text"].splitlines() if re.match(r"^[A-Z]+\d+ \| ", line)]
        assert 0 < len(cells) <= 2000, len(cells)
        assert 'Next: read_file(path="big.xlsx", sheet="Sheet", offset=' in out["text"]


def test_docx_and_pptx_read(tmp_path):
    docx_code = (
        "import docx\nd = docx.Document()\nd.add_heading('Title here', 1)\nd.add_paragraph('Body text')\n"
        "t = d.add_table(rows=2, cols=2)\nt.cell(0,0).text='h1'\nt.cell(0,1).text='h2'\n"
        "t.cell(1,0).text='a'\nt.cell(1,1).text='b'\nd.save(path)\n"
    )
    pptx_code = (
        "import pptx\np = pptx.Presentation()\ns = p.slides.add_slide(p.slide_layouts[1])\n"
        "s.shapes.title.text = 'Deck title'\ns.placeholders[1].text = 'First bullet'\n"
        "s.notes_slide.notes_text_frame.text = 'Speaker note'\n"
        "p.slides.add_slide(p.slide_layouts[5]).shapes.title.text = 'Second'\np.save(path)\n"
    )
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "d.docx", docx_code)
        make_fixture(backend, "p.pptx", pptx_code)
        doc = fileop(backend, "read", path="d.docx")
        assert doc["ok"] is True, doc
        assert "[p1] (Heading 1) Title here" in doc["text"]
        assert "[p2] (Normal) Body text" in doc["text"]
        assert "[table 1]" in doc["text"] and "h1 | h2" in doc["text"] and "a | b" in doc["text"]
        slides = fileop(backend, "read", path="p.pptx")
        assert slides["ok"] is True, slides
        assert "[slide 1] Deck title" in slides["text"]
        assert "First bullet" in slides["text"] and "notes: Speaker note" in slides["text"]
        assert "[slide 2] Second" in slides["text"]
        window = fileop(backend, "read", path="p.pptx", offset=2, limit=1)
        assert "[slide 1]" not in window["text"] and "[slide 2] Second" in window["text"]


def test_inspect_reports_xlsx_sheets(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "plain.xlsx", XLSX_CODE)
        out = fileop(backend, "inspect", path="plain.xlsx")
        assert out["ok"] is True
        assert "sheets: Sheet1 (A1:B3), Data (A1:B3)" in out["text"], out["text"]


def test_corrupt_docx_read_returns_ok_false_text(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "x.docx", "open(path, 'wb').write(b'PK\\x03\\x04' + b'garbage' * 40)")
        make_fixture(backend, "good.txt", "open(path, 'w').write('fine\\n')")
        for _ in range(3):
            out = fileop(backend, "read", path="x.docx")
            assert out["ok"] is False
            assert out["text"].startswith("could not open 'x.docx' as DOCX:"), out["text"]
            assert out["text"].endswith("try inspect_file or read it as text")
            assert "Traceback" not in out["text"]
        again = fileop(backend, "read", path="good.txt")
        assert again["ok"] is True and "fine" in again["text"]


def test_encrypted_xlsx_read_is_ok_false_text(tmp_path):
    code = (
        "head = b'\\xd0\\xcf\\x11\\xe0\\xa1\\xb1\\x1a\\xe1' + bytes(504)\n"
        "body = 'EncryptionInfo'.encode('utf-16-le') + 'EncryptedPackage'.encode('utf-16-le')\n"
        "open(path, 'wb').write(head + body)\n"
    )
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "locked.xlsx", code)
        out = fileop(backend, "read", path="locked.xlsx")
        assert out["ok"] is False
        assert out["text"].startswith("could not open 'locked.xlsx' as XLSX:")
        assert "encrypted" in out["text"] and "Traceback" not in out["text"]
