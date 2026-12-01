"""The three office tools end to end on the real office image (area d).

Marked `docker`: skipped unless MOKINJAY_SANDBOX_DOCKER=1 and the image is built
(`bash docker/office/build.sh 1`). Run:

    newgrp docker -c "cd backend && MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_office_tools_docker.py -q -m docker"
"""

import asyncio
import base64
import dataclasses
import io
import re
import threading
import zipfile

import openpyxl
import pytest

from app.services import agent_tools
from app.services.sandbox.fileops.office import dropped_features
from unit_tests.test_office_launcher_docker import _docker_ready

pytestmark = pytest.mark.docker

if not _docker_ready():
    pytest.skip("office image or MOKINJAY_SANDBOX_DOCKER=1 missing", allow_module_level=True)

from unit_tests.office_box import OfficeBox  # noqa: E402

JOB_ID = re.compile(r"^[0-9a-f]{16}$")


def tools_of(box: OfficeBox, *, tool_images: bool = True) -> dict:
    tools = agent_tools.office_tools(box.session, tool_images=tool_images, write=True)
    return {tool.name: tool for tool in tools}


def call(tool, **args):
    return asyncio.run(tool.ainvoke(args))


def run_python(box: OfficeBox, code: str) -> None:
    result = box.session.execute_python(code)
    assert result.error is None, result.error
    assert "Traceback" not in result.stderr, result.stderr


def delivered_names(box: OfficeBox) -> list[str]:
    return sorted(file.name for file in box.session.collect_run_outputs().files)


def processes(box: OfficeBox) -> str:
    return box.python(
        "import glob\n"
        "for p in glob.glob('/proc/[0-9]*/cmdline'):\n"
        "    try: print(open(p).read().replace(chr(0), ' '))\n"
        "    except OSError: pass\n"
    )


def test_recalculate_end_to_end():
    with OfficeBox() as box:
        run_python(
            box,
            "import openpyxl\n"
            "wb = openpyxl.Workbook(); ws = wb.active\n"
            "ws['A1'] = 4; ws['A2'] = '=A1*2'; ws['A3'] = '=1/0'\n"
            "wb.save('/app/output/book.xlsx')\n",
        )
        text = call(tools_of(box)["office_recalculate"], path="book.xlsx")
        assert "#DIV/0!" in text
        assert "recalculated 'book.xlsx'" in text
        files = {file.name: file.data for file in box.session.collect_run_outputs().files}
        assert list(files) == ["book.xlsx"]
        values = openpyxl.load_workbook(io.BytesIO(files["book.xlsx"]), data_only=True).active
        assert values["A2"].value == 8
        assert values["A3"].value == "#DIV/0!"


def test_convert_end_to_end_with_a_library_input(tmp_path):
    with OfficeBox() as maker:
        legacy = maker.legacy(maker.make_xlsx_formulas(), "xlsx", "xls")
    (tmp_path / "staged.xls").write_bytes(legacy)
    with OfficeBox(data_dir=str(tmp_path)) as box:
        convert = tools_of(box)["office_convert"]
        text = call(convert, path="staged.xls", to="xlsx")
        assert "converted 'staged.xls' to 'staged.xlsx'" in text
        assert "unchanged" in text
        box.put("/app/output/inside.xls", legacy)
        text = call(convert, path="inside.xls", to="xlsx")
        assert "converted 'inside.xls' to 'inside.xlsx'" in text
        assert delivered_names(box) == ["inside.xls", "inside.xlsx", "staged.xlsx"]
        assert box.get("/app/data/staged.xls") == legacy  # the staged original is unchanged
        assert (tmp_path / "staged.xls").read_bytes() == legacy


def test_render_end_to_end():
    with OfficeBox() as box:
        run_python(
            box,
            "import docx\n"
            "d = docx.Document(); d.add_heading('Render test', 1); d.add_paragraph('Hello')\n"
            "d.save('/app/output/doc.docx')\n"
            "docx.Document().save('/app/output/empty.docx')\n",
        )
        tools = tools_of(box)
        out = call(tools["office_render"], path="doc.docx")
        images = [block for block in out if block["type"] == "image"]
        assert 1 <= len(images) <= 4
        for image in images:
            assert base64.b64decode(image["base64"])[:3] == b"\xff\xd8\xff"
        blank = call(tools["office_render"], path="empty.docx")
        assert "the render is blank" in blank
        assert delivered_names(box) == ["doc.docx", "empty.docx"]  # no render file appeared


def test_timeout_leaves_nothing_behind_and_the_next_call_works():
    with OfficeBox() as box:
        box.put("/app/output/book.xlsx", box.make_xlsx_formulas())
        normal = box.session._config
        box.session._config = dataclasses.replace(normal, office_timeout_seconds=0.3)
        recalculate = tools_of(box)["office_recalculate"]
        text = call(recalculate, path="book.xlsx")
        assert text.startswith("Tool error (timeout)"), text
        assert "soffice" not in processes(box)
        assert [n for n in box.ls("/app/office") if JOB_ID.match(n)] == []
        box.session._config = normal
        text = call(recalculate, path="book.xlsx")
        assert "recalculated 'book.xlsx'" in text, text


def test_two_simultaneous_calls_are_serialised():
    with OfficeBox() as box:
        for name in ("one", "two"):
            run_python(
                box,
                "import openpyxl\n"
                f"wb = openpyxl.Workbook(); ws = wb.active; ws['A1'] = '{name}'; ws['B1'] = '=LEN(A1)'\n"
                f"wb.save('/app/output/{name}.xlsx')\n",
            )
        jobs: list[str] = []
        events: list[str] = []
        real = box.backend.exec_as

        def recording(uid, argv, timeout, *args, **kwargs):
            jobs.extend(a for a in argv if JOB_ID.match(a))
            events.append("start")
            try:
                return real(uid, argv, timeout, *args, **kwargs)
            finally:
                events.append("end")

        box.backend.exec_as = recording
        recalculate = tools_of(box)["office_recalculate"]
        results: dict[str, str] = {}

        def worker(name):
            results[name] = call(recalculate, path=f"{name}.xlsx")

        threads = [threading.Thread(target=worker, args=(n,)) for n in ("one", "two")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=300)
        assert all("recalculated" in text for text in results.values()), results
        assert len(jobs) == 2 and jobs[0] != jobs[1]
        assert events == ["start", "end", "start", "end"]  # never interleaved
        files = {file.name: file.data for file in box.session.collect_run_outputs().files}
        for name in ("one", "two"):
            sheet = openpyxl.load_workbook(io.BytesIO(files[f"{name}.xlsx"]), data_only=True).active
            assert sheet["A1"].value == name
            assert sheet["B1"].value == 3


def test_recalculate_names_dropped_features():
    with OfficeBox() as box:
        run_python(
            box,
            "import openpyxl\n"
            "from openpyxl.chart import BarChart, Reference\n"
            "from openpyxl.drawing.image import Image\n"
            "from PIL import Image as PI\n"
            "PI.new('RGB', (20, 20), 'red').save('/app/work/pic.png')\n"
            "wb = openpyxl.Workbook(); ws = wb.active\n"
            "for i in range(1, 6): ws.append([i, i * 2])\n"
            "chart = BarChart(); chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=5))\n"
            "ws.add_chart(chart, 'D2'); ws.add_image(Image('/app/work/pic.png'), 'D20')\n"
            "ws['C1'] = '=SUM(A1:A5)'\n"
            "wb.save('/app/output/rich.xlsx')\n",
        )
        before = box.get("/app/output/rich.xlsx")
        tools = tools_of(box)
        text = call(tools["office_recalculate"], path="rich.xlsx")
        after = box.get("/app/output/rich.xlsx")

        def names(data):
            return zipfile.ZipFile(io.BytesIO(data)).namelist()

        lost = dropped_features(names(before), names(after))
        if lost:
            assert f"LibreOffice dropped: {', '.join(lost)}" in text
        else:
            assert "LibreOffice dropped" not in text
        # The rewrite is stated where the model reads it: the tool description.
        assert "rewritten by LibreOffice" in tools["office_recalculate"].description
