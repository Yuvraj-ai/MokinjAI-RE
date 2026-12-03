# Office sandbox image, launcher and office tools (area d): whole-area review

LibreOffice Calc, Writer and Impress now run in a separate sandbox image behind a project-written launcher. The launcher runs as uid 10001 and confines the soffice child with seccomp and Landlock. A kernel-side `office_prepare` / `office_finish` / `office_cleanup` trio and `SandboxSession.run_office` serialise each job. Three tools (`office_recalculate`, `office_render`, `office_convert`) are attached by `agent_runtime` when Document output or files-in-play select the office image. A missing image degrades the run to the base image with one `unavailable` card. The hard constraints hold: no file under `public`/`api_key` changed, no deletions in the diff, no migration, no secrets or dates/hashes in the steering additions, and the launcher is original code. The tasks fit together. The findings below are small and none blocks shipping.

Watch for: (1) `office_recalculate` tells the model `.xls` works while the kernel refuses it (confirmed); (2) the Docker `exec_as` OOM probe and the exec itself can raise uncaught `TimeoutExpired`/`OSError` instead of a `SandboxError` (likely).

**Verdict**: APPROVED

## High-level view

The package lock, image build, label/tag scheme and drift gate match R1 and R2. The lock regeneration after Debian drift was done with owner approval and is recorded in the verifies file.

Confinement is applied to the soffice child between fork and exec. The launcher stays unconfined so it can remove its own profile and tmp dirs. This is a recorded build-time call. Traced Landlock path lists, the `required` three-app conversions, the permission scheme and the pre-created-symlink refusal are each backed by a real-image docker test.

The kernel ops, `run_office`, host `exec_as` (Docker and Instabox daemon route) and `classify_outcome` agree on exit codes (64, 78, 79, 80, 124, 137, 143, signals above 128). The only seam that deviates from the spec's "never raises" guarantee is the Docker `exec_as` subprocess handling.

Runtime wiring follows R4. `/v1` and subagents never pass `file_switches`, so they never reach the office image. A regression test covers this.

<details>
<summary>Issues (4)</summary>

1. **Recalculate tool description says xls** (confirmed, low) — `OfficeRecalculateInput.path` in `agent_tools.py` says "(.xlsx or .xls)", but `RECALC_EXT` is `("xlsx", "ods")`, so an `.xls` call is refused after the model was told it works. Change the description to xlsx or ods.
2. **Uncaught subprocess errors in `DockerBackend.exec_as`** (likely, low) — `_oom_events()` calls `subprocess.run(..., timeout=...)` with no `try`; a hung Docker daemon raises `TimeoutExpired` before the exec, although the spec says a failed `memory.events` read counts as "no growth". A missing docker binary raises `OSError` from the main run. Neither is a `SandboxError`, so `run_office` skips cleanup and the daemon route answers 500. Catch `subprocess.SubprocessError`/`OSError` in `_oom_events` (return None) and map the exec failure to `CONTAINER_ERROR`.
3. **Tool timeout leaves the job running** (possible, low) — `asyncio.wait_for(asyncio.to_thread(run_office))` stops waiting at 150 s but the thread keeps the session lock until the job ends. The worst-case sum (30 s prepare, 65 s exec, 30 s finish) stays under 150 s, so this matters only if a fileop hangs. No change unless a hang is seen.
4. **Daemon-side confinement setting undocumented** (possible, low) — on Instabox the daemon reads `SANDBOX_OFFICE_CONFINEMENT` from its own settings and ignores the API's value. `backend/deploy/README-sandbox-daemon.md` and `daemon.env.example` do not mention it. Add one line.

</details>

<details>
<summary>Details</summary>

### Exec classification and failure handling across host, daemon and session

`classify_outcome`, `DockerBackend.exec_as`, the daemon `/office` route and `SandboxSession.run_office` share the same exit-code constants and `SandboxError` kinds. After a lost-kind error the session marks itself lost and skips cleanup, since the container is gone. Only the two uncaught paths in issue 2 break the "never raises for a sandbox failure" contract of `run_office`.

### Image selection and sizing

`_sandbox_config` applies the office image first, then persist sizing, so a persist run with no files reserves 512 + 216 + 128 + 64 = 920 MB as specified. `_plan_slot` and `stream_turn` pass `office` only when true, so existing test doubles are unaffected. The measured peaks (431 MiB memory, 121 of 128 MiB tmpfs on the 18 MiB workbook) leave the 20 MiB input cap in place. The tmpfs margin is tight, so a workbook near the cap is the most likely first failure in practice; it surfaces as a `CODE_ERROR` with the stderr tail, as the spec states.

### Tests and records

The commit messages and the verifies file cover every builder-verifies item of spec section 7 with a test or a measurement. The full gate recorded one environmental failure (`test_health_db_reports_ok`, no reachable app DB from the worktree). The Debian tracker lists four open LibreOffice CVEs for the installed version. Setting confinement to `required` in production remains an owner action.

</details>

<details>
<summary>File map</summary>

Image and tooling: `docker/Dockerfile.sandbox-office`, `docker/office/{lo_launch,package_lock,trace_paths,image_tag}.py`, `docker/office/build.sh`, `docker/office-packages.lock`. Host: `sandbox/{office,backends,docker_backend,instabox_backend,session}.py`, `sandbox/daemon/{app,store}.py`, `config.py`. Kernel: `fileops/{office,dispatch,limits,state}.py`, `readers/pdf.py`, `kernel.py`. Runtime: `agent_runtime.py`, `agent_tools.py`. Tests: the `test_office_*` files, `office_box.py`, `office_helpers.py`, and the `/v1` regression test. Steering: six `.kiro/steering` files.

</details>
