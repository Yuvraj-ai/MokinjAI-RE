# Review: area (b) file tools, spec and plan

Reviewed: `2026-11-26-file-handling-file-tools-spec.md` and `plans/2026-11-26-file-handling-file-tools.md` against the design (Area (b), §5, §9, §10.3), the decision log and the owner's brief. The worktree (`.worktrees/file-handling`, head `de3f384`) was read to check claims against code.

Overall: the documents cover every requirement of the area with acceptance criteria and tasks. No owner decision is reopened and nothing from Deferred or Not chosen is built. `/v1` is pinned by Task 0, rerun at Tasks 14, 15, 16a and 16d. One finding, in Task 9, breaks that guarantee for deployments that have not rebuilt the image.

## Findings

### 1. HIGH: Task 9 always passes the new kernel flags, which breaks every run (including `/v1`) on an image or daemon host that has not been rebuilt, and makes the old-image handshake test unreachable

Where: spec R10 ("`DockerBackend.start` and `SubprocessBackend.start` append `--max-output-files`, `--max-output-bytes` ... and `--persist-output` (when set)"); plan Task 9 test `test_docker_kernel_command_has_cap_flags_always_and_persist_flag_when_set`; spec R12 handshake; plan Task 17 `test_old_image_is_refused_in_persist_mode`.

Problem, checked in code:
- `kernel.py::main` (l.318-322) uses `argparse` with no `parse_known_args`. An old kernel given `--max-output-files` exits with a usage error. `DockerBackend.start` launches the kernel with `docker exec -d`, so the host sees a successful exec and then a socket that never appears (the error is only in `/app/ipc/kernel.log`).
- Because the cap flags are appended always, every sandbox start on a host whose `mokinjay-sandbox:1` image was not rebuilt fails, for `/v1` and legacy runs too. That contradicts "the `/v1` regression tests must hold" in the brief and the "legacy per-job reset unchanged" claim in R10. Task 0 does not catch it (it uses a fake session and never builds the command). The remote Instabox daemon has the same exposure when its code is updated before its image.
- The handshake in R12 cannot fire for an old image either: with `--persist-output` the old kernel never starts, so there is no first reply to inspect. `test_old_image_is_refused_in_persist_mode` would see a start failure, not `UNSUPPORTED_PERSIST_MESSAGE`. The sentence "a `fileop` job on an image without `fileops` fails with the kernel's unknown-kind error" is unreachable too: `kernel.py` and `fileops/` ship in one image, so a new kernel always has `fileops`. The handshake does remain valid for the other case (an old daemon that ignores `persist_output`, so a new kernel runs in legacy mode and replies without `files`).

Fix:
- R10 and Task 9: append `--persist-output --max-output-files N --max-output-bytes N` only when `spec.persist_output` is true. Replace the "cap flags always" test with `test_non_persist_kernel_command_is_unchanged` (assert the command string equals today's string byte for byte, built from the committed test of area a) and `test_persist_kernel_command_has_all_three_flags`. Add the same check for `SubprocessBackend` argv.
- R12 and Task 10: when persist is on and the kernel does not start, `DockerBackend.start` must read the tail of `kernel.log` (it already reads it for start failures; confirm) and, if it contains `unrecognized arguments`, raise `SandboxError(container_error, UNSUPPORTED_PERSIST_MESSAGE)`. Add `test_old_kernel_flag_error_maps_to_the_rebuild_message` (fake log text) and keep the first-reply handshake for the old-daemon case.
- Task 17 `test_old_image_is_refused_in_persist_mode`: expect the rebuild message from the start-failure mapping, and add `test_old_image_still_runs_legacy_jobs` (same scratch image, non-persist session: a normal `execute_python` succeeds).
- Remove the unreachable "fileop on an image without fileops" sentence from R12.

### 2. MEDIUM: design §9 item 8 lists the image pixel cap as a measured value, and no task measures the memory of validating or reading an image near `PIXEL_CAP`

Where: spec R11 step 5, R8, `PIXEL_CAP = 40_000_000`; plan Tasks 12b, 12c and 17.

Problem: output validation does `verify()` then `load()` on an image up to 40,000,000 pixels, and `read_file` decodes and re-encodes one. A 40 MP RGBA image is about 160 MB decoded, plus the re-encode copy, inside a container of 792 MB at the smallest tier that also holds a 216 MB output tmpfs and the kernel namespace. Task 12c only tests a header declaring 100,000 x 100,000 (rejected before decoding). A valid image just under the cap is never run, so an OOM kill (the `lost` case) is untested, and the builder-verifies item is not a task.

Fix: add to Task 17 `test_image_near_the_pixel_cap_validates_and_reads_within_memory`: write a valid PNG of 39,900,000 pixels (for example 6,000 x 6,650, solid colour so it stays small on disk) through `execute_python`; assert it appears in `delivered`, call `read_file` on it with `images=True`, assert `ok` and one JPEG block, record `VmHWM` before and after, and assert the container is still alive. If it fails, lower `PIXEL_CAP` or make `_check_image` skip `load()` for images over a stated pixel count (verify plus header only), record the figure in the decision log, and update the constant in spec §3.

### 3. NIT: Task 17 Step 4 says "the nine calls in spec §8"; the spec §8 lists twelve

Fix: change to "the twelve calls".

### 4. NIT: Task 13 puts model-input helpers, seven tools, image blocks, both Python tool modes and the user-tool JSON change in one commit

Fix: split into 13a (`model_inputs` helpers, read and write tools, wrapper mapping, image blocks) and 13b (`sandbox_python_tool` modes and `user_tool` persist JSON). The test lists already separate cleanly.

### 5. NIT: read tools attach when only Document output is on (build-time call 1), which differs from the design text

Recorded as an owner-overrulable call with the reason (the stale error tells the model to read again), and Task 17 Step 4 records the difference. No change needed.

### 6. NIT: R9 says the kernel "calls `fileops.run_op(...)`" and also "imports `from fileops.dispatch import dispatch`"

They are the same function under two names. Say once: the kernel imports `fileops.dispatch.dispatch`; `fileops.run_op` is the package re-export used by tests.

## Coverage check

| Requirement of area (b) | Where covered |
|---|---|
| Gate by `file_features`, `/v1` untouched, §5.2 regression test | R1, R16; Task 0 (planned first), rerun at 14, 15, 16a, 16d; `public.py` source check; Task 18 diff check |
| Seven tools, names, args, defaults | R6, R7, §4; Tasks 5a-5c, 6, 13 |
| Ledger rules including hash cap, stale, partial read, error texts | R5; Tasks 4, 6, 7c, 14b |
| Virtual root, copy-on-write, symlink and escape rejection | R4, R7; Tasks 3, 6 |
| Name collisions (§10.3 choice 2) | R3; Task 14 |
| Images in tool results, mechanism, 4 pages, 12 MiB, `image_tool_message` | R8; Tasks 12b, 13, 14b |
| `fileop` transport, daemon pass-through, import path | R9; Tasks 8b, 9, 11, 12a |
| Persist mode, manifest, validation, caps, quarantine | R10, R11; Tasks 7a-7c, 8a, 12c |
| Memory formula and margin setting | R14; Tasks 9, 15, 17 |
| Run end, abnormal ends, container loss, events | R12, R13; Tasks 10, 16b |
| System prompt block | R15; Task 14 |
| Requirements file, reportlab, DejaVu, stop rule | R18; Task 11 |
| Builder-verifies (§9 items 8 and 13 and the area's own three) | Spec §7; Tasks 9, 12a, 13, 16b, 17 (item 8's pixel cap is finding 2) |
| Deferred / Not chosen not built | Out-of-scope list in spec §1; no audio, video, DOCX preview, typed edit tools, delete/move/copy/diff |

## Verified Assumptions

- `routers/public.py` has two `stream_turn` calls (l.187, 212) and `routers/playground.py` one (l.149); the plan edits only the Playground one.
- `chat_files._GENERATED_MIME_TYPES = CHAT_UPLOAD_MIME_TYPES | {"application/json"}` (l.225); `persist_generated_files`, `GeneratedFileInput`, `PersistResult` and `delivered_payload` exist.
- `fileops/validators.py` already has `zip_entry_count`, `zip_precheck`, `is_encrypted`, `is_macro_enabled`, `strict_utf8`, `strict_json`, `FileOpsError`; `file_sniff.py` already imports from `fileops`, so the Task 2 re-export adds no new import cycle.
- `file_sniff._EXTENSION_MIME` has only csv, md, markdown, txt and json; every other text name (html, svg, py) falls back to `text/plain`, matching `kinds.mime_for`.
- `SandboxSession.uses_docker` exists (session.py l.117); `model_profiles.lookup_profile(provider, model_id)` exists; `model_inputs.accepts_image` exists.
- `Kernel._dispatch` knows only `python` and `tool` (l.202-208), as the plan states.
- Build order is consistent: Task 4 before 5a, 7c before 8a, 9 before 15, 10 before 13, 11 before 12a-12c.

## Unverified or Wrong Assumptions

- Wrong: a new kernel started with unknown flags is not the problem, but an old kernel given the new flags exits (finding 1). The plan assumes an old image still starts and replies without `files`.
- Unverified: that `docker exec -d` start failure surfaces the `kernel.log` text to the host; the plan must confirm which path reads the log before relying on it (finding 1 fix).
- Unverified: memory of validating a near-cap image inside the 792 MB container (finding 2).

## Verdict

CHANGES_REQUESTED (1 HIGH, 1 MEDIUM, 4 NIT).
