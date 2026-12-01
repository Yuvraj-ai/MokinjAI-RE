"""A real office container for the docker-marked office tests (area d).

`OfficeBox` starts one `SandboxSession` on the office image with the `/app/office`
tmpfs and persisted output, and offers what the tests need around it: putting and
reading files as the kernel user (uid 1000), running Python there, running `soffice`
directly as uid 10001 (to build legacy fixtures and positive controls), and running a
launcher job the way the kernel and the host split the work (kernel makes the job tree,
the launcher runs as uid 10001).
"""

from __future__ import annotations

import base64
import dataclasses
import subprocess
import uuid
from dataclasses import dataclass

from app.services.sandbox.backends import ExecOutcome, SandboxConfig
from app.services.sandbox.office import OFFICE_UID, OFFICE_ROOT, launcher_argv
from app.services.sandbox.session import SandboxSession

KERNEL_USER = "1000:1000"


@dataclass
class JobResult:
    job: str
    outcome: ExecOutcome
    box: "OfficeBox"

    def read_out(self, name: str) -> bytes:
        return self.box.get(f"{OFFICE_ROOT}/{self.job}/out/{name}")


class OfficeBox:
    def __init__(self, *, data_dir: str | None = None, **overrides) -> None:
        """`overrides` are `SandboxConfig` fields replaced after the office config is built."""
        config = SandboxConfig(backend="docker").with_office_image()
        config = config.with_persisted_output(office_tmpfs_mb=config.office_tmpfs_mb)
        if overrides:
            config = dataclasses.replace(config, **overrides)
        self.session = SandboxSession(config=config, persist_output=True, data_dir=data_dir)
        self._direct_count = 0

    def __enter__(self) -> "OfficeBox":
        self.session.start()
        return self

    def __exit__(self, *exc) -> None:
        self.session.close()

    # -- plumbing ----------------------------------------------------------- #

    @property
    def backend(self):
        return self.session._backend

    @property
    def cid(self) -> str:
        return self.backend._container_id

    def _exec(self, args: list[str], *, user: str = KERNEL_USER, data: bytes | None = None,
              timeout: float = 120) -> subprocess.CompletedProcess:
        command = ["docker", "exec"]
        if data is not None:
            command.append("-i")
        command += ["--user", user, self.cid, *args]
        return subprocess.run(command, input=data, capture_output=True, timeout=timeout)

    def put(self, path: str, data: bytes) -> None:
        result = self._exec(["sh", "-c", f"cat > '{path}'"], data=data)
        assert result.returncode == 0, result.stderr

    def get(self, path: str) -> bytes:
        result = self._exec(["cat", path])
        assert result.returncode == 0, result.stderr
        return result.stdout

    def python(self, code: str, user: str = KERNEL_USER) -> str:
        result = self._exec(["python", "-c", code], user=user)
        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        return result.stdout.decode("utf-8", "replace")

    def ls(self, path: str) -> list[str]:
        result = self._exec(["ls", "-A", path])
        assert result.returncode == 0, result.stderr
        return sorted(result.stdout.decode().split())

    def mountinfo(self, path: str) -> str:
        text = self._exec(["cat", "/proc/self/mountinfo"]).stdout.decode()
        for line in text.splitlines():
            fields = line.split()
            if len(fields) > 5 and fields[4] == path:
                return line
        raise AssertionError(f"{path} is not a mount point")

    def _python_bytes(self, code: str) -> bytes:
        wrapped = (
            "import base64, io, sys\n" + code + "\n"
            "sys.stdout.write(base64.b64encode(_buf.getvalue()).decode())\n"
        )
        return base64.b64decode(self.python(wrapped))

    # -- direct soffice (fixtures and positive controls) --------------------- #

    def soffice_direct(self, args: list[str], *, timeout: float = 90,
                       registry: str | None = None) -> ExecOutcome:
        """Run `soffice` as uid 10001 with a throwaway profile (no launcher, no confinement).

        `registry` is the text of a `registrymodifications.xcu` placed in the profile first.
        """
        self._direct_count += 1
        profile = f"{OFFICE_ROOT}/direct-{self._direct_count}"
        env = {"HOME": profile, "TMPDIR": profile, "SAL_USE_VCLPLUGIN": "svp", "LANG": "C.UTF-8"}
        argv = [
            "/usr/bin/soffice", "--headless", "--norestore", "--nolockcheck", "--nodefault",
            "--nologo", "--nofirststartwizard", f"-env:UserInstallation=file://{profile}", *args,
        ]
        office_user = f"{OFFICE_UID}:{OFFICE_UID}"
        pipe = f"{OFFICE_ROOT}/.lo-pipe"  # /var/tmp points here (the OSL pipe)
        self._exec(["sh", "-c", f"mkdir -p {profile}/in && chmod 0777 {profile} {profile}/in"])
        self._exec(["mkdir", "-p", "-m", "0700", pipe], user=office_user)
        if registry is not None:
            self._exec(["sh", "-c", f"mkdir -p {profile}/user && chmod 0777 {profile}/user"])
            self.put(f"{profile}/user/registrymodifications.xcu", registry.encode())
            self._exec(["chmod", "0644", f"{profile}/user/registrymodifications.xcu"])
        try:
            return self.backend.exec_as(OFFICE_UID, argv, timeout, env, workdir=profile)
        finally:
            # profile files belong to uid 10001: remove them as that user
            self._exec(["rm", "-rf", profile, pipe], user=office_user)
            self._exec(["rm", "-rf", profile])  # the emptied directory is uid 1000's

    def legacy(self, data: bytes, ext: str, to: str) -> bytes:
        """Convert `data` (a modern file) to the legacy format `to` ("doc", "xls", "ppt")."""
        self._direct_count += 1
        base = f"{OFFICE_ROOT}/legacy-{self._direct_count}"
        self._exec(["sh", "-c", f"mkdir -p {base} && chmod 0777 {base}"])
        self.put(f"{base}/legacy.{ext}", data)
        self._exec(["chmod", "0644", f"{base}/legacy.{ext}"])
        outcome = self.soffice_direct(
            ["--convert-to", to, "--outdir", base, f"{base}/legacy.{ext}"]
        )
        assert outcome.exit_code == 0, outcome.stderr
        result = self.get(f"{base}/legacy.{to}")
        self._exec(["rm", "-rf", base], user=f"{OFFICE_UID}:{OFFICE_UID}")
        self._exec(["rm", "-rf", base])
        return result

    # -- launcher jobs -------------------------------------------------------- #

    def job(self, job: str | None, mode: str, source: bytes, ext: str, target: str,
            confinement: str = "off", *, extra_in: dict[str, bytes] | None = None,
            timeout: float = 90) -> JobResult:
        """Make the job tree as the kernel does, then run the launcher as uid 10001."""
        job = job or uuid.uuid4().hex[:16]
        base = f"{OFFICE_ROOT}/{job}"
        self._exec(["sh", "-c", f"mkdir -m 0755 {base} {base}/in && mkdir -m 0777 {base}/out"])
        self.put(f"{base}/in/input.{ext}", source)
        self._exec(["chmod", "0644", f"{base}/in/input.{ext}"])
        for name, data in (extra_in or {}).items():
            self.put(f"{base}/in/{name}", data)
            self._exec(["chmod", "0644", f"{base}/in/{name}"])
        argv = launcher_argv(
            job, mode, source=f"input.{ext}", target=target, confinement=confinement
        )
        outcome = self.backend.exec_as(OFFICE_UID, argv, timeout, workdir=OFFICE_ROOT)
        return JobResult(job, outcome, self)

    def cleanup(self, job: str) -> None:
        self._exec(["rm", "-rf", f"{OFFICE_ROOT}/{job}"])

    # -- fixture builders (made inside the container with the image's libraries) --- #

    def make_docx(self) -> bytes:
        return self._python_bytes(
            "import docx\n"
            "d = docx.Document(); d.add_heading('Office test', 1)\n"
            "d.add_paragraph('Hello from Writer.')\n"
            "_buf = io.BytesIO(); d.save(_buf)"
        )

    def make_xlsx_formulas(self) -> bytes:
        return self._python_bytes(
            "import openpyxl\n"
            "wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Data'\n"
            "for i in range(1, 6):\n"
            "    ws.cell(i, 1, f'k{i}'); ws.cell(i, 2, i * 10)\n"
            "ws['D1'] = '=_xlfn.XLOOKUP(\"k3\",A1:A5,B1:B5)'\n"
            "ws['D2'] = '=SUMPRODUCT(B1:B5,B1:B5)'\n"
            "ws['D3'] = '=1/0'\n"
            "_buf = io.BytesIO(); wb.save(_buf)"
        )

    def make_pptx(self) -> bytes:
        return self._python_bytes(
            "import pptx\n"
            "p = pptx.Presentation(); s = p.slides.add_slide(p.slide_layouts[1])\n"
            "s.shapes.title.text = 'Office test'; s.placeholders[1].text = 'Hello from Impress.'\n"
            "_buf = io.BytesIO(); p.save(_buf)"
        )
