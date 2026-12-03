# File tools (area b): whole-area build review

The area adds a sandbox-side `fileops` package (resolver, ledger, readers, text edit, manifest, validation, finish), a persist-output mode in the kernel, a host `SandboxSession.execute_fileop` and `collect_run_outputs`, seven file tools plus a persist-aware `execute_python`, run-end delivery through area e's `persist_generated_files`, and a memory formula for the larger container. It is gated by `file_features` and the agent's switches, so only the Playground reaches it. I reviewed the diff `de3f384..HEAD` (37 commits, 67 files) against the spec, plan, decision log, brief and the recorded results. I did not re-run the suites.

Hard constraints hold. `routers/public.py` and `services/api_keys.py` are untouched. There is no Alembic file in the diff, so the chain is unchanged. No file is deleted. No `docs/` or `.env` path is in the diff, and a scan of added lines found no secret-like literals. `/v1` regression tests (R16) are present and pass in the recorded runs. The only router change is one added `file_features=True` argument in the Playground chat route.

Watch for: only the minor items below. None blocks.

**Verdict**: APPROVED

## High-level view

The gate is tight. `build_tools` takes `file_switches=None` by default, and that path is the old code. `_subagent_runner` and `/v1` never reach the resolver. The legacy kernel command, the legacy `execute_python` description and the legacy JSON keys are pinned byte-identical by tests. A remote daemon or image that predates persist mode fails fast with a rebuild message, so persist mode on an old image cannot silently drop files.

Run-end delivery sits before the message write on the normal, stop and error-with-content paths, runs once, and never fails the turn. Container loss is told apart from a kernel-reported timeout, which keeps the files. The memory formula matches the spec (792, 1496, 920) and a persist run always reserves.

The ledger guard answers as normal text, so the failure-limit middleware does not count it. A scripted run through the real middleware verifies this.

<details>
<summary>Issues (4)</summary>

1. **Unused `RESERVED_TOOL_NAMES`** (confirmed) — the constant in `agent_tools.py` matches spec R3 but `_attach_file_tools` builds its reserved set from the attached tools. Behaviour meets the R3 criteria; mark it unused or wire it in with area c. Do not delete it.
2. **Files mode lists undelivered `/app/output` writes** (likely) — with Document upload on and output off, `execute_python` still returns names of files written to `/app/output` that never reach the user. Suppress `files` in that mode or leave it for area h.
3. **Image block shape unverified against a real provider** (possible) — tests prove the `ToolMessage` keeps the standard image block, but no test shows a provider adapter accepting it inside a tool message. Check once with a real key; the text-only path is the fallback.
4. **Flaky sampling test** (confirmed, recorded) — `test_nofile_peak_under_a_pandas_workload` (area a) failed once under load and passed on rerun. Watch it in the final run.

</details>

<details>
<summary>Details</summary>

### Gating and name collisions
`_attach_file_tools` follows spec R1 and AC3. A subprocess backend gets nothing. Output-only agents get the read tools because a stale-edit message tells the model to read again. A non-file tool whose name matches case-insensitively is skipped with one WARNING and an `unavailable` line, and the file tools are appended after the filtered list, so the built-in always wins. `RESERVED_TOOL_NAMES` is defined but not read (issue 1).

### Run-end delivery
`_deliver_once` runs at most once. It is called on the normal path before the final message write, on the stop path, and on the error path only when the assistant row survives. Events are remembered into activity. A failure inside delivery degrades to `storage_error` for the known names while keeping `container_lost` entries, as R13 requires.

### Session and daemon plumbing
`_dispatch` marks the run lost only for raised container, resource and timeout failures. A first reply without `files` in persist mode sets `_unsupported` and blocks later calls. The remote daemon reads `persist_output` as a strict boolean, and an old daemon ignores the key, which ends in the same rebuild message. The Instabox body now always carries `persist_output` (false for legacy runs); the daemon ignores unknown keys, so `/v1` runs are unaffected.

### Files mode and `/app/output`
In files mode the session is not in persist mode, so `execute_python` still collects `generated_files` and returns their names in `files`. They are never persisted. The description tells the model not to use `/app/output`, so this only matters if it writes there anyway (issue 2).

### Memory and caps
`with_persisted_output` follows R14 exactly. The recorded measurements (50 files, about 190 MiB in 0.7 s; kernel peak +12.9 MiB; a 90 MiB DOCX fixed by memory-mapping after a red test; a 39.9 MP image at about 242 MB peak) were taken against the real image.

### Test coverage
About 8,000 test lines: unit tests, real-container tests for readers, validators, caps, noexec and loss, and scripted middleware runs. Recorded final results: 2150 passed, 21 skipped, 0 failed (non-docker); docker 74 passed with 1 known area-a failure (memory-limit test, pre-existing on base). Not tested: a real provider receiving an image inside a tool message (issue 3), and a real remote daemon (the owner action is recorded in the decision log).

### Decision log and steering
Build-time calls are recorded per task, including the spec-over-plan call for `zip_limits` and the kernel flags added only in persist mode. Steering files were updated and hold no secrets or dates.

</details>

<details>
<summary>File map</summary>

- `backend/app/services/sandbox/fileops/**`: new sandbox-side package (browse, dispatch, finish, kinds, ledger, limits, manifest, paths, readers, reasons, render, state, textedit, validate, validators)
- `sandbox/kernel.py`, `protocol.py`, `session.py`, `backends.py`, `docker_backend.py`, `instabox_backend.py`, `daemon/store.py`: persist mode, fileop job, host session methods, config
- `agent_tools.py`, `agent_runtime.py`, `file_switches.py`, `model_inputs.py`, `routers/playground.py`, `config.py`: tools, gating, delivery, prompt block, setting
- `file_sniff.py`: memory-mapped zip reads
- `docker/Dockerfile.sandbox`, `docker/sandbox-requirements.txt`: pinned libraries, fileops copy, fonts
- `.kiro/steering/*`: state updates
- `backend/unit_tests/**`: new and updated test files

Full diff: `git -C .worktrees/file-handling diff de3f384..HEAD`

</details>
