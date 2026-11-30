"""Each pack pitfall as an assertion against the pinned libraries in the real image (area c).

Marked `docker`: needs the socket, the image `mokinjay-sandbox:1` and MOKINJAY_SANDBOX_DOCKER=1. Run:

    newgrp docker -c "cd backend && MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_file_guides_docker.py -q -m docker -s"

A failure means a pack claim is wrong for the pinned libraries: fix the pack, not the test.
"""

import json

import pytest

from app.services.sandbox.backends import SandboxConfig
from app.services.sandbox.session import SandboxSession

pytestmark = pytest.mark.docker


@pytest.fixture(scope="module")
def session():
    box = SandboxSession(config=SandboxConfig(backend="docker"))
    try:
        box.start()
        yield box
    finally:
        box.close()


def run(session, code: str) -> dict:
    """Run code in the container; the code prints one JSON line, which is returned parsed."""
    result = session.execute_python(code)
    assert result.error is None, result.error
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    data = json.loads(lines[-1])
    print(data)
    return data


def test_xlsx_formula_has_no_cached_value_until_recalculated(session):
    out = run(session, """
import json, openpyxl
wb = openpyxl.Workbook(); ws = wb.active
ws["A1"] = 1; ws["A2"] = "=A1*2"
wb.save("/app/work/f1.xlsx")
v = openpyxl.load_workbook("/app/work/f1.xlsx", data_only=True).active["A2"].value
print(json.dumps({"value": v}))
""")
    assert out["value"] is None


def test_xlsx_data_only_save_replaces_formulas(session):
    out = run(session, """
import json, openpyxl
wb = openpyxl.Workbook(); ws = wb.active
ws["A1"] = 1; ws["A2"] = "=A1*2"
wb.save("/app/work/f2.xlsx")
d = openpyxl.load_workbook("/app/work/f2.xlsx", data_only=True)
d.save("/app/work/f2b.xlsx")
v = openpyxl.load_workbook("/app/work/f2b.xlsx").active["A2"].value
print(json.dumps({"value": v}))
""")
    assert not str(out["value"]).startswith("=")


def test_xlsx_text_starting_with_equals_can_be_stored_as_text(session):
    out = run(session, """
import json, openpyxl
wb = openpyxl.Workbook(); ws = wb.active
c = ws["A1"]; c.value = "=1+1"; c.data_type = "s"
wb.save("/app/work/f3.xlsx")
c2 = openpyxl.load_workbook("/app/work/f3.xlsx").active["A1"]
print(json.dumps({"value": c2.value, "type": c2.data_type}))
""")
    assert out == {"value": "=1+1", "type": "s"}


def test_xlsx_load_workbook_supports_keep_vba_and_read_only(session):
    out = run(session, """
import inspect, json, openpyxl
print(json.dumps({"params": list(inspect.signature(openpyxl.load_workbook).parameters)}))
""")
    assert {"keep_vba", "read_only", "data_only"} <= set(out["params"])


def test_xlsx_merged_cell_value_lives_in_the_anchor_cell(session):
    out = run(session, """
import json, openpyxl
wb = openpyxl.Workbook(); ws = wb.active
ws["A1"] = "x"; ws.merge_cells("A1:B1")
wb.save("/app/work/f4.xlsx")
w = openpyxl.load_workbook("/app/work/f4.xlsx").active
print(json.dumps({"a1": w["A1"].value, "b1": w["B1"].value}))
""")
    assert out == {"a1": "x", "b1": None}


def test_docx_paragraph_text_flattens_runs(session):
    out = run(session, """
import json
from docx import Document
doc = Document(); p = doc.add_paragraph()
p.add_run("bold").bold = True; p.add_run(" plain")
before = len(p.runs)
p.text = "x"
print(json.dumps({"before": before, "after": len(p.runs), "bold": p.runs[0].bold}))
""")
    assert out == {"before": 2, "after": 1, "bold": None}


def test_docx_has_comments_api_and_no_tracked_change_api(session):
    out = run(session, """
import inspect, json
from docx import Document
from docx.text.paragraph import Paragraph
doc = Document()
names = [n.lower() for n in dir(doc) + dir(Paragraph)]
print(json.dumps({
    "has_add_comment": hasattr(doc, "add_comment"),
    "params": list(inspect.signature(doc.add_comment).parameters),
    "tracked": [n for n in names if "tracked" in n or "revision" in n],
}))
""")
    assert out["has_add_comment"] is True
    assert out["params"][0] == "runs"
    assert out["tracked"] == []


def test_docx_headers_are_not_in_document_paragraphs(session):
    out = run(session, """
import json
from docx import Document
doc = Document()
doc.sections[0].header.paragraphs[0].text = "HEADER"
doc.add_paragraph("body")
doc.save("/app/work/h.docx")
d = Document("/app/work/h.docx")
print(json.dumps({
    "in_body": "HEADER" in [p.text for p in d.paragraphs],
    "in_header": d.sections[0].header.paragraphs[0].text,
}))
""")
    assert out == {"in_body": False, "in_header": "HEADER"}


def test_pptx_has_no_duplicate_slide(session):
    out = run(session, """
import json
from pptx import Presentation
print(json.dumps({"dup": hasattr(Presentation().slides, "duplicate_slide")}))
""")
    assert out["dup"] is False


def test_pptx_text_frame_text_flattens_runs(session):
    out = run(session, """
import json
from pptx import Presentation
from pptx.util import Inches
prs = Presentation(); slide = prs.slides.add_slide(prs.slide_layouts[6])
tf = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text_frame
p = tf.paragraphs[0]
r1 = p.add_run(); r1.text = "a"; r1.font.bold = True
r2 = p.add_run(); r2.text = "b"; r2.font.bold = False
before = len(p.runs)
tf.text = "y"
print(json.dumps({"before": before, "after": len(tf.paragraphs[0].runs)}))
""")
    assert out == {"before": 2, "after": 1}


def test_pptx_add_picture_rejects_svg(session):
    out = run(session, """
import json
from pptx import Presentation
from pptx.util import Inches
open("/app/work/a.svg", "w").write('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>')
prs = Presentation(); slide = prs.slides.add_slide(prs.slide_layouts[6])
try:
    slide.shapes.add_picture("/app/work/a.svg", Inches(1), Inches(1))
    print(json.dumps({"raised": False}))
except Exception as exc:
    print(json.dumps({"raised": True, "type": type(exc).__name__}))
""")
    assert out["raised"] is True


def test_pptx_add_picture_emf_behaviour(session):
    out = run(session, """
import json, struct
from pptx import Presentation
from pptx.util import Inches
header = struct.pack("<II", 1, 88) + struct.pack("<4i", 0, 0, 99, 99) + struct.pack("<4i", 0, 0, 2646, 2646)
header += struct.pack("<I", 0x464D4520) + struct.pack("<III", 0x10000, 0, 1)
header += struct.pack("<HH", 0, 0) + struct.pack("<III", 0, 0, 0)
header += struct.pack("<ii", 1920, 1080) + struct.pack("<ii", 508, 286)
header = header.ljust(88, b"\\0")
eof = struct.pack("<IIIII", 14, 20, 0, 16, 20)
open("/app/work/a.emf", "wb").write(header + eof)
prs = Presentation(); slide = prs.slides.add_slide(prs.slide_layouts[6])
try:
    pic = slide.shapes.add_picture("/app/work/a.emf", Inches(1), Inches(1))
    print(json.dumps({"ok": True, "content_type": pic.image.content_type}))
except Exception as exc:
    print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:80]}))
""")
    assert out == {"ok": True, "content_type": "image/x-wmf"}


def test_pptx_colour_is_hex_without_hash(session):
    out = run(session, """
import json
from pptx.dml.color import RGBColor
RGBColor.from_string("FF0000")
try:
    RGBColor.from_string("#FF0000")
    print(json.dumps({"hash_raised": False}))
except ValueError:
    print(json.dumps({"hash_raised": True}))
""")
    assert out["hash_raised"] is True


def test_reportlab_unescaped_markup_fails_and_escaping_fixes_it(session):
    out = run(session, """
import json
from xml.sax.saxutils import escape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph
style = getSampleStyleSheet()["Normal"]
try:
    Paragraph("<b>x", style); raw = "ok"
except ValueError:
    raw = "ValueError"
Paragraph(escape("<b>x"), style)
print(json.dumps({"raw": raw}))
""")
    assert out["raw"] == "ValueError"


def test_reportlab_dejavu_renders_cyrillic_and_lacks_cjk(session):
    out = run(session, """
import json, os
import pypdf
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
exists = os.path.exists(path) and os.path.exists("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
pdfmetrics.registerFont(TTFont("DejaVuSans", path))
c = canvas.Canvas("/app/work/t.pdf"); c.setFont("DejaVuSans", 12)
c.drawString(72, 700, "\\u041f\\u0440\\u0438\\u0432\\u0435\\u0442"); c.save()
text = pypdf.PdfReader("/app/work/t.pdf").pages[0].extract_text()
face = TTFont("D", path).face
print(json.dumps({
    "exists": exists,
    "cyrillic": "\\u041f\\u0440\\u0438\\u0432\\u0435\\u0442" in text,
    "cjk": 0x4E2D in face.charToGlyph,
    "attr": "charToGlyph",
}))
""")
    assert out["exists"] is True
    assert out["cyrillic"] is True
    assert out["cjk"] is False


def test_reportlab_pinned_minimum(session):
    out = run(session, """
import json, reportlab
print(json.dumps({"version": reportlab.Version}))
""")
    assert tuple(int(part) for part in out["version"].split(".")[:3]) >= (5, 1, 0)


def test_scanned_pdf_has_no_text_layer(session):
    out = run(session, """
import json
import pypdf
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
img = Image.new("RGB", (200, 100), "white")
c = canvas.Canvas("/app/work/scan.pdf")
c.drawInlineImage(img, 72, 600)
c.save()
text = pypdf.PdfReader("/app/work/scan.pdf").pages[0].extract_text()
print(json.dumps({"text": text.strip()}))
""")
    assert out["text"] == ""
