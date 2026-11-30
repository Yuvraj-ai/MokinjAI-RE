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
import json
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


# -- PDF and image readers (Task 12b) ----------------------------------------- #

PDF_CODE = """
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
c = canvas.Canvas(path, pagesize=A4)
for n in range(1, {pages} + 1):
    c.drawString(72, 700, 'Hello page %d' % n)
    if n == 1:
        c.rect(72, 500, 200, 60)
        c.line(172, 500, 172, 560)
        c.line(72, 530, 272, 530)
        c.drawString(80, 540, 'cellA')
        c.drawString(180, 540, 'cellB')
        c.drawString(80, 510, 'cellC')
        c.drawString(180, 510, 'cellD')
    c.showPage()
c.save()
"""

BLANK_PDF_CODE = """
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
c = canvas.Canvas(path, pagesize=A4)
c.showPage()
c.save()
"""

NOISE_PDF_CODE = """
import os
from PIL import Image
from reportlab.pdfgen import canvas
Image.frombytes('RGB', (2000, 2000), os.urandom(2000 * 2000 * 3)).save('/app/work/fx/noise.png')
c = canvas.Canvas(path, pagesize=(2000, 2000))
for n in range(4):
    c.drawImage('/app/work/fx/noise.png', 0, 0, 2000, 2000)
    c.showPage()
c.save()
"""


def test_pdf_text_tables_and_no_text_layer(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "t.pdf", PDF_CODE.format(pages=2))
        make_fixture(backend, "blank.pdf", BLANK_PDF_CODE)
        out = fileop(backend, "read", path="t.pdf")
        assert out["ok"] is True, out
        assert "[page 1]" in out["text"] and "Hello page 1" in out["text"] and "Hello page 2" in out["text"]
        assert "cellA" in out["text"] and "cellD" in out["text"]
        assert "pages." in out["text"] and "End of file" in out["text"]
        blank = fileop(backend, "read", path="blank.pdf")
        assert "no text layer on this page" in blank["text"]


def test_pdf_page_images_are_capped(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "six.pdf", PDF_CODE.format(pages=6))
        out = fileop(backend, "read", path="six.pdf", pages="1-6", **{"as": "images"})
        assert out["ok"] is True, out
        assert len(out["images"]) == 4
        assert "2 page(s) left out" in out["text"]
        for item in out["images"]:
            data = base64.b64decode(item["base64"])
            assert data[:2] == b"\xff\xd8" and item["mime_type"] == "image/jpeg"
        code = (
            "import base64, io, json\nfrom PIL import Image\n"
            f"items = {[i['base64'] for i in out['images']]!r}\n"
            "print(json.dumps([max(Image.open(io.BytesIO(base64.b64decode(b))).size) for b in items]))\n"
        )
        sides = json.loads(run_python(backend, code).stdout)
        assert all(side <= 2000 for side in sides), sides


def test_page_images_stop_at_the_base64_budget(tmp_path):
    with persist_backend(tmp_path) as backend:
        run_python(backend, "import os\nos.makedirs('/app/work/fx', exist_ok=True)\npath = '/app/output/noise.pdf'\n" + NOISE_PDF_CODE)
        out = fileop(backend, "read", path="noise.pdf", pages="1-4", timeout=90, **{"as": "images"})
        assert out["ok"] is True, out["text"]
        assert sum(len(i["base64"]) for i in out["images"]) <= 12 * 2**20
        assert len(out["images"]) < 4
        assert "left out" in out["text"]


def test_library_image_returns_an_image_block(tmp_path):
    alpha_code = "from PIL import Image\nImage.new('RGBA', (10, 20), (255, 0, 0, 100)).save(path)\n"
    big_code = "from PIL import Image\nImage.new('RGB', (4000, 1000), (0, 128, 0)).save(path, quality=95)\n"
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "alpha.png", alpha_code)
        make_fixture(backend, "big.jpg", big_code)
        alpha = fileop(backend, "read", path="alpha.png")
        assert alpha["ok"] is True and alpha["images"][0]["mime_type"] == "image/png"
        assert "dimensions: 10x20" in alpha["text"]
        big = fileop(backend, "read", path="big.jpg")
        assert big["images"][0]["mime_type"] == "image/jpeg"
        code = (
            "import base64, io\nfrom PIL import Image\n"
            f"print(Image.open(io.BytesIO(base64.b64decode({big['images'][0]['base64']!r}))).size)"
        )
        assert run_python(backend, code).stdout.strip() == "(2000, 500)"


def test_images_false_on_a_pdf_returns_metadata_and_the_sentence(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "t.pdf", PDF_CODE.format(pages=2))
        out = fileop(backend, "read", path="t.pdf", images=False, **{"as": "images"})
        assert out["ok"] is True and out["images"] == []
        assert "pages: 2" in out["text"] and "cannot receive images inside a tool result" in out["text"]


def test_images_false_on_a_library_image_returns_metadata_and_the_sentence(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "a.png", "from PIL import Image\nImage.new('RGB', (10, 20)).save(path)\n")
        out = fileop(backend, "read", path="a.png", images=False)
        assert out["ok"] is True and out["images"] == []
        assert "dimensions: 10x20" in out["text"] and "cannot receive images inside a tool result" in out["text"]


def test_as_images_on_docx_is_refused_with_the_text(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "d.docx", "import docx\ndocx.Document().save(path)\n")
        for flag in (True, False):
            out = fileop(backend, "read", path="d.docx", images=flag, **{"as": "images"})
            assert out["ok"] is False
            assert 'as="images" works on PDF files and images' in out["text"]


def test_inspect_reports_pages_and_dimensions(tmp_path):
    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "three.pdf", PDF_CODE.format(pages=3))
        make_fixture(backend, "a.png", "from PIL import Image\nImage.new('RGB', (10, 20)).save(path)\n")
        assert "pages: 3" in fileop(backend, "inspect", path="three.pdf")["text"]
        assert "dimensions: 10x20" in fileop(backend, "inspect", path="a.png")["text"]


def test_grep_catastrophic_regex_times_out_in_the_image(tmp_path):
    import time

    with persist_backend(tmp_path) as backend:
        make_fixture(backend, "a.txt", "open(path, 'w').write('a' * 40 + 'b')")
        started = time.monotonic()
        response = backend.run(
            JobRequest(kind="fileop", tool_name="grep", tool_args={"pattern": "(a+)+$", "path": "a.txt"}, timeout=1),
            timeout=30,
        )
        assert time.monotonic() - started < 10
        assert response.status == "timeout"
        assert run_python(backend, "print('alive')").stdout.strip() == "alive"


# -- Task 12c: library-backed output validation --------------------------------- #

VALIDATOR_FIXTURES = r"""
import os, struct, zlib
from PIL import Image
import docx, openpyxl, pptx
from reportlab.pdfgen import canvas
from pypdf import PdfWriter

out = '/app/output'
os.makedirs(out, exist_ok=True)
docx.Document().save(out + '/good.docx')
wb = openpyxl.Workbook(); wb.active['A1'] = 1; wb.save(out + '/good.xlsx')
pptx.Presentation().save(out + '/good.pptx')
c = canvas.Canvas(out + '/good.pdf'); c.drawString(72, 700, 'hi'); c.save()
Image.new('RGB', (8, 8)).save(out + '/good.png')
data = open(out + '/good.docx', 'rb').read()
open(out + '/cut.docx', 'wb').write(data[: len(data) // 2])
import zipfile
with zipfile.ZipFile(out + '/good.docx') as src, zipfile.ZipFile(out + '/broken.docx', 'w') as dst:
    for item in src.infolist():
        dst.writestr(item.filename, b'<not xml' if item.filename == 'word/document.xml' else src.read(item.filename))

def chunk(tag, body):
    return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body) & 0xFFFFFFFF)

ihdr = struct.pack('>IIBBBBB', 100000, 100000, 8, 2, 0, 0, 0)
open(out + '/huge.png', 'wb').write(
    b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', zlib.compress(b'\x00')) + chunk(b'IEND', b'')
)
writer = PdfWriter(); writer.add_blank_page(72, 72); writer.encrypt('secret')
with open(out + '/locked.pdf', 'wb') as handle:
    writer.write(handle)
"""


def _files_of(response):
    return response.files or {}


def test_validators_with_the_real_libraries(tmp_path):
    with persist_backend(tmp_path) as backend:
        reply = run_python(backend, VALIDATOR_FIXTURES, timeout=90)
        files = _files_of(reply)
        delivered = {item["name"] for item in files["delivered"]}
        rejected = {item["name"]: item["reason"] for item in files["not_delivered"]}
        assert {"good.docx", "good.xlsx", "good.pptx", "good.pdf", "good.png"} <= delivered, files
        assert rejected["cut.docx"] == "zip_limits"  # spec R11: a failed zip precheck is zip_limits
        assert rejected["broken.docx"] == "invalid_format"
        assert rejected["huge.png"] == "pixel_cap"
        assert rejected["locked.pdf"] == "invalid_format"


def test_a_docm_name_without_macro_parts_passes_as_docx(tmp_path):
    with persist_backend(tmp_path) as backend:
        reply = run_python(backend, "import docx\ndocx.Document().save('/app/output/plain.docm')\n")
        delivered = {item["name"] for item in _files_of(reply)["delivered"]}
        assert "plain.docm" in delivered, _files_of(reply)


def test_dejavu_font_is_present(tmp_path):
    with persist_backend(tmp_path) as backend:
        out = run_python(backend, "import os\nprint(os.path.exists('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))")
        assert out.stdout.strip() == "True"


def test_reportlab_writes_a_unicode_pdf_with_dejavu(tmp_path):
    code = (
        "from reportlab.pdfbase import pdfmetrics\nfrom reportlab.pdfbase.ttfonts import TTFont\n"
        "from reportlab.pdfgen import canvas\n"
        "pdfmetrics.registerFont(TTFont('DejaVu', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))\n"
        "c = canvas.Canvas('/app/output/g.pdf')\nc.setFont('DejaVu', 14)\n"
        "c.drawString(72, 700, 'Γειά σου κόσμε')\nc.save()\n"
    )
    with persist_backend(tmp_path) as backend:
        reply = run_python(backend, code)
        assert "g.pdf" in {item["name"] for item in _files_of(reply)["delivered"]}, _files_of(reply)


NEAR_CAP_CODE = r"""
import subprocess, sys
subprocess.run([sys.executable, '-c',
    "from PIL import Image; Image.new('RGB', (6316, 6316), (10, 120, 30)).save('/app/output/near.png')"],
    check=True)
"""


def test_an_image_near_the_pixel_cap_validates_and_reads_inside_the_container(tmp_path):
    with persist_backend(tmp_path) as backend:
        reply = run_python(backend, NEAR_CAP_CODE, timeout=120)
        assert "near.png" in {item["name"] for item in _files_of(reply)["delivered"]}, _files_of(reply)
        out = fileop(backend, "read", path="near.png", timeout=120)
        assert out["ok"] is True, out["text"]
        assert len(out["images"]) == 1
        peak = run_python(
            backend, "import re\nprint(re.search(r'VmHWM:\\s+(\\d+) kB', open('/proc/self/status').read()).group(1))"
        )
        print(f"VmHWM_kB={peak.stdout.strip()}")
        assert int(peak.stdout.strip()) < 600 * 1024
