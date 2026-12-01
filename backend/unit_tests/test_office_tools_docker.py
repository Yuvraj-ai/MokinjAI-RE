"""The three office tools end to end on the real office image (area d).

Marked `docker`: skipped unless MOKINJAY_SANDBOX_DOCKER=1 and the image is built
(`bash docker/office/build.sh 1`). Run:

    newgrp docker -c "cd backend && MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_office_tools_docker.py -q -m docker"
"""

import asyncio
import base64
import dataclasses
import io
import pathlib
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
LARGE_ROWS = 140000  # calibrated so the workbook is close to OFFICE_INPUT_MAX_BYTES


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


# -- 21b: OOM, signal, large-workbook and pids measurements ------------------ #

MIB = 1024 * 1024

BIG_WORKBOOK = (
    "import random, xlsxwriter\n"
    "random.seed(7)\n"
    "wb = xlsxwriter.Workbook('/app/output/big.xlsx', {{'constant_memory': True, 'tmpdir': '/app/output'}})\n"
    "ws = wb.add_worksheet('Data')\n"
    "for r in range({rows}):\n"
    "    ws.write_row(r, 0, [random.random() * 1e6 for _ in range(10)])\n"
    "ws.write_formula({rows}, 0, '=SUM(A1:A{rows})')\n"
    "wb.close()\n"
)


def cgroup_value(box: OfficeBox, name: str) -> int:
    return int(box.python(f"print(open('/sys/fs/cgroup/{name}').read().strip())"))


def test_oom_of_soffice_is_reported_as_resource_limit():
    with OfficeBox(memory="160m") as box:
        run_python(box, BIG_WORKBOOK.format(rows=60000))
        text = call(tools_of(box)["office_recalculate"], path="big.xlsx")
        assert text.startswith("Tool error (resource_limit)"), text


def test_signal_killed_child_names_the_signal(monkeypatch):
    from app.services.sandbox import office

    launcher = pathlib.Path(__file__).resolve().parents[2] / "docker" / "office" / "lo_launch.py"
    marker = 'if __name__ == "__main__":'
    source = launcher.read_text()
    assert marker in source
    probe = source.replace(
        marker,
        "def soffice_argv(*_a, **_k):\n    return ['/bin/sh', '-c', 'kill -SEGV $$']\n\n\n" + marker,
    )
    with OfficeBox(office_confinement="off") as box:
        box.put("/app/office/probe_launch.py", probe.encode())
        box._exec(["chmod", "0644", "/app/office/probe_launch.py"])
        box.put("/app/output/book.xlsx", box.make_xlsx_formulas())
        monkeypatch.setattr(office, "LAUNCHER_PATH", "/app/office/probe_launch.py")
        text = call(tools_of(box)["office_recalculate"], path="book.xlsx")
        assert text.startswith("Tool error (code_error)"), text
        assert "killed by signal 11" in text
        assert [n for n in box.ls("/app/office") if JOB_ID.match(n)] == []


def test_large_workbook_fits_the_office_budget():
    """Builder-verifies item 11: a workbook near the input cap fits memory, pids and tmpfs."""
    import time

    from app.services.sandbox.fileops.limits import OFFICE_INPUT_MAX_BYTES

    rows = LARGE_ROWS
    with OfficeBox() as box:
        run_python(box, BIG_WORKBOOK.format(rows=rows))
        size = len(box.get("/app/output/big.xlsx"))
        assert 0.8 * OFFICE_INPUT_MAX_BYTES <= size <= OFFICE_INPUT_MAX_BYTES, size
        timings: dict[str, float] = {}
        real = box.session._office_fileop

        def timed(op, args):
            start = time.monotonic()
            try:
                return real(op, args)
            finally:
                timings[op] = time.monotonic() - start

        box.session._office_fileop = timed
        used: list[int] = []
        done = threading.Event()

        def sample():
            code = "import shutil; print(shutil.disk_usage('/app/office').used)"
            while not done.is_set():
                used.append(int(box.python(code)))
                done.wait(1.0)

        sampler = threading.Thread(target=sample)
        sampler.start()
        start = time.monotonic()
        try:
            text = call(tools_of(box)["office_recalculate"], path="big.xlsx")
        finally:
            done.set()
            sampler.join(timeout=30)
        wall = time.monotonic() - start
        assert "recalculated 'big.xlsx'" in text, text
        limit = cgroup_value(box, "memory.max")
        memory_peak = cgroup_value(box, "memory.peak")
        pids_peak = cgroup_value(box, "pids.peak")
        print(
            f"\nMEASURE large workbook: bytes={size} wall={wall:.1f}s "
            f"memory.peak={memory_peak / MIB:.0f}MiB of {limit / MIB:.0f}MiB "
            f"pids.peak={pids_peak} office_tmpfs_peak={max(used) / MIB:.0f}MiB "
            f"office_prepare={timings['office_prepare']:.1f}s office_finish={timings['office_finish']:.1f}s"
        )
        assert memory_peak < 0.9 * limit
        assert pids_peak < 256
        assert max(used) < box.session._config.office_tmpfs_size_mb * MIB
        assert timings["office_prepare"] < 20 and timings["office_finish"] < 20


@pytest.mark.parametrize("kind", ["writer", "calc", "impress"])
def test_pids_peak_per_office_application(kind):
    """Review finding 3: measure the pids peak of a Writer, Calc and Impress job."""
    with OfficeBox() as box:
        if kind == "writer":
            box.put("/app/output/f.docx", box.make_docx())
            call(tools_of(box)["office_render"], path="f.docx")
        elif kind == "calc":
            box.put("/app/output/f.xlsx", box.make_xlsx_formulas())
            call(tools_of(box)["office_recalculate"], path="f.xlsx")
        else:
            box.put("/app/output/f.pptx", box.make_pptx())
            call(tools_of(box)["office_render"], path="f.pptx")
        peak, limit = cgroup_value(box, "pids.peak"), cgroup_value(box, "pids.max")
        print(f"\nMEASURE pids.peak {kind}={peak} (limit {limit})")
        assert peak < limit
