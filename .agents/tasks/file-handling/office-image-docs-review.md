# Review: area (d) office image, spec and plan

Reviewed: `docs/superpowers/specs/2026-11-26-file-handling-office-image-spec.md` (read in full), `docs/superpowers/plans/2026-11-26-file-handling-office-image.md` (header, Global Constraints, Review Focus, Tasks 1 to 23 and self-review read). Checked against the design (Area (d), §5.3, §9, §10.1, §10.3), the decision log, the brief and the worktree code at `.worktrees/file-handling`.

**Verdict: CHANGES_REQUESTED** (6 MEDIUM, 8 NIT, 0 HIGH).

Overall the documents are strong. Every design requirement of area (d) maps to a requirement with acceptance criteria, the stop rule is an early task, `/v1` and API keys are untouched, and nothing from the Deferred or Not chosen lists is built. The findings below are specific defects a builder would hit.

## Findings

### MEDIUM

**1. `parse_simulation` is specified two different ways, and the plan's version breaks the lock.**
Spec R2 says names come from the `Inst <name> (` lines. Plan Task 1 Step 4 says "`parse_simulation` matches `^Inst (\S+) `". The second pattern also matches upgrade lines, which `apt-get install -s` prints as `Inst libssl3t64 [3.5.1-1] (3.5.2-1 Debian-Security:13/stable-security [amd64])` when the base image lags the security archive (the spec itself notes the packages come from `stable-security`). Those packages are already installed, so they are in the `before` list. `verify-installed` subtracts that list, so the upgraded names would show up as `missing` and fail the build, and `generate` would write non-closure names into the lock.
Fix: in Task 1 use `^Inst (\S+) \(` (new installs only). Add a test `test_parse_simulation_skips_upgrades` with the line above, expecting it excluded. Add one sentence to R2 saying upgrades of installed packages are not part of the closure. Also have `generate` print the upgrade names separately so the builder sees them.

**2. The stop-rule whitelist was fixed from the planning simulation, so the "expected set" is circular, and the owner never sees the extra packages before the lock is committed.**
Decision 3c and the brief stop on "Java or any other extra dependency / any package outside the expected set". The only evidence of the expected set is OFFICE's count of 186, with no names. Spec R2 puts 19 names outside `lib*`, `fonts-*` and `libreoffice-*` into `EXPECTED_PATTERNS` (`gnupg`, `gpg`, `gpg-agent`, `dirmngr`, `pinentry-curses`, `gpgsm`, `procps`, `x11-common`, `iso-codes`, `coinor-*`, and others). Plan Task 2 Step 3 then only sends an `info` message and commits the lock at once. Design Area (d) says the lock is committed only after the owner has seen an unexpected list. A GPG agent stack and `procps` are not obviously part of "LibreOffice", so this pre-approves the exact kind of extra dependency the owner asked to be asked about.
Fix (concrete, keeps the early gate): in Task 2 add a Step 2b that runs the simulation twice on `python:3.12-slim-trixie`, once without `fonts-dejavu` and once with it. Assert the first list has exactly 186 names (OFFICE's number) and the second adds only names matching `^fonts-dejavu`. Only names in the 186-list are expected. Any name outside `lib*`/`fonts-*`/`libreoffice-*` that is not in the 186-list is a `warning` stop. For the non-library names that are in the 186-list, send the `info` message as now. Reword "the four `fonts-dejavu-*` packages the base image already carries" in spec R2 and Task 2: in the office simulation they are packages to install; only `Dockerfile.sandbox` carries them already.

**3. Task 21b forbids the one adjustment the design anticipates for the pids limit.**
Design area (a) says: "LibreOffice starts more processes; the office tier may need a higher value, measured with the launcher in place (area d)", and area (a)'s hand-off to area (d) is to measure it. Task 21b asserts `pids.peak` below 256 and, on failure, says to lower `OFFICE_INPUT_MAX_BYTES` and "never change ... the pids limit". Input size does not lower the process count, so the instruction cannot resolve a failure and removes the allowed fix.
Fix: add to Task 21b "if `pids.peak` is above half of `SANDBOX_PIDS_LIMIT`, add `office_pids_limit` to `SandboxConfig` (set in `with_office_image()`, default 256, passed to `--pids-limit` only for the office image), record the measured value as a build-time call, and add a unit test in `test_office_settings.py` and one `_run_command` assertion". Otherwise state "peak recorded, 256 kept" as the passing outcome.

**4. Landlock rules are built from paths after the launcher's check, with no `O_NOFOLLOW` or post-open verification, so the leftover-thread scenario the design models is not closed.**
The design's threat is a leftover uid-1000 thread that swaps `in/` or `out/` for a symlink ("so a leftover thread cannot redirect LibreOffice's reads or writes through a link"). The scheme checks with `lstat` in the launcher (`check_job_dirs`), but the child opens the rule paths later, in `child_confinement` (plan Task 10: "open path with `O_PATH|O_CLOEXEC`", no `O_NOFOLLOW`). uid 1000 owns `<job>/`, so it can rename `out` and put a symlink to `/app/work` in its place between the check and the `landlock_add_rule` open. LibreOffice would then get write access to `/app/work` and the confinement claim ("not `/app/work`") fails.
Fix: in spec R8 and Task 10, open the three job paths with `O_PATH|O_NOFOLLOW|O_DIRECTORY|O_CLOEXEC`, then `fstat` the descriptor and require uid 1000, directory, and for `in/` and `out/` that the parent is the expected `<job>` inode; fail with exit 79 otherwise. Perform `check_job_dirs` on the opened descriptors, not on paths. Add a unit test with a fake filesystem layer where the path becomes a symlink after `check_job_dirs` (expects `UnsafeJob`/79) and a docker test that swaps `out/` for a symlink in a preexec hook.

**5. Several docker tests that prove security properties are written to pass on first run, with no red step.**
Task 12b Step 2 says "fails or passes ... they are regression tests". Task 13c Step 2 says the first test "passes on the image of Task 13b". Task 13d Step 2 says "green". Task 13b Step 3 is the same. The conventions require a failing test first and seen failing. For these tests a vacuous pass is the main risk (the plan's own Review Focus 2 asks for positive controls), and area (a) recorded that its tests were "checked by mutation".
Fix: for each of 12b, 13b Step 3, 13c and 13d add a step "mutation check": make one temporary change in a scratch copy (for example `os.umask(0o022)` instead of `0` for the deletability test; drop the `O_NOFOLLOW`/lstat check for the symlink test; drop the seccomp install for the ptrace/socket test; drop the `Basic/` content from the macro fixture's registry rule for the macro test), see the test fail, revert, rebuild, see it pass. Record the mutation names in the commit body.

**6. The design's "memory budget queue" test for office runs is not in the spec or the plan.**
Design Area (d) test strategy lists "concurrency: two jobs and the memory budget queue". Spec R4 says `budget.py` is unchanged because `SlotRequest` reserves `config.memory_mb`. Task 19's `test_plan_slot_office_reserves_the_container_memory` only checks the requested number; it does not show that a second office run waits when the office-sized request (920 MB) does not fit. Nothing in R4's acceptance covers the queue.
Fix: add to Task 19 a test `test_second_office_run_queues_when_the_budget_is_full` modelled on `test_sandbox_queue.py`: with the per-workspace budget set to 1,000 MB, two `_plan_slot(..., office=True, persist_output=True)` slots of 920 MB each, the second `wait()` yields a queue position until the first releases. Add it to R4's acceptance list.

### NIT

**7. `<area start>` is used in Task 23 but never recorded.** Steps 2 and 3 diff against `<area start>`. Area e recorded its start hash in the log. Fix: Task 1 Step 1 also runs `git rev-parse HEAD` and writes it in the log under the new heading (the log is untracked, so the hash is allowed there).

**8. Count and heading mismatches in the log task.** Task 22 Step 2 says "the nine proposed calls of spec §8"; §8 lists thirteen and R16's acceptance says "every call of §8". The new section is a top-level `## Build-time calls (office image, area d)`, while the log's existing convention is `### <area>` entries under the one `## Build-time calls` heading. Fix: say "all thirteen" and use `### Office image (area d)` under `## Build-time calls`.

**9. The unconfined launcher is a same-uid target and the spec does not say what the confined child can still do to it.** Moving confinement to the child (a sound, recorded call) leaves a live uid-10001 parent. Seccomp denies `ptrace` and `process_vm_*`, and Landlock grants no write on `/proc`, but the child can still `kill` the launcher (skipping cleanup, bounded by the tmpfs). Fix: add one line to spec §9 Risks, and add to Task 13c a probe that the confined child cannot open `/proc/<ppid>/mem` for writing and cannot ptrace the parent. State that Landlock scoping (ABI 6) is not used.

**10. Exit 137 is ambiguous and can hide an out-of-memory kill.** `classify_outcome` maps 137 to `TIMEOUT`, but the launcher also returns 137 when its child was killed by SIGKILL (the OOM killer). When `memory.events` is unreadable (cgroup v1, which the spec treats as "no growth") an OOM would be reported as a timeout, which the model is told not to retry. Fix: in `classify_outcome` treat 137 as `TIMEOUT` only when `timed_out` is set or the measured wall time is at least `timeout`; otherwise `CODE_ERROR` with `LibreOffice was killed by signal 9 (possibly the memory limit)`. Add a case to `test_classify_outcome_table`; `exec_as` has the elapsed time.

**11. Daemon body validation is split across two places in spec R5.** The daemon paragraph lists only `job`, `mode`, `timeout`; the `source` and `target` regexes appear in the Instabox paragraph, while Task 7 tests them on the daemon route. Fix: move the two validations (including the per-mode target list) into the daemon bullet.

**12. `env` for `exec_as` is unspecified in `run_office`.** R9 passes `env` and Task 17's first test lists uid, argv, timeout and workdir but not env. Design area (a) says `docker exec` passes an explicit `--env` list. Fix: state the value (`{}` is enough because the launcher builds the child's environment and `PYTHON_PATH` is absolute) and assert it in `test_recalculate_sequence`.

**13. Baked-file comparison and `__pycache__`.** There is no `.dockerignore`, so `COPY .../fileops` bakes host `__pycache__` files, and pytest regenerates them after the build. Fix: R1's acceptance and `test_baked_files_match_the_worktree` should compare `*.py` files only.

**14. `_sandbox_config` already has an `office_tmpfs_mb` parameter (used by `with_persisted_output`).** The plan adds `office: bool` beside it without stating precedence. Fix: say that `office=True` sets the mount from `config.office_tmpfs_mb` and the old parameter is ignored in that case (or must equal it), and cover it with one assertion in `test_sandbox_config_office_persist_without_files`.

## Checks requested by the task

| Check | Result |
|---|---|
| Every requirement of the area covered with acceptance criteria | Yes, R1 to R16 map to design Area (d), §5.3 and §9 items 3, 4, 5, 8, 14, 15, 16; gap: memory-budget queue test (finding 6) |
| No decision reopened | Yes. Four amendments of design wording are recorded build-time calls (child-only confinement, `required` at any ABI, office_recalculate/convert only with Document output, missing-image fallback); none changes a log decision. Finding 2 concerns how decision 3c is applied. |
| Nothing from Deferred or Not chosen is built | Yes: no warm daemon, no per-call container, no DOCX/PPTX to PDF deliverable, no CJK, no HTML input, no custom seccomp profile, no gVisor |
| Java/extra-package stop rule is an explicit early task | Yes, Task 2 (checker in Task 1), with the Dockerfile build check; see findings 1 and 2 for defects in it |
| `/v1` and API keys untouched | Yes: R15, Global Constraints, Task 20 regression test, Task 23 Step 3 |
| TDD tasks bite-sized with files, signatures, tests, commits | Yes overall; findings 5 and 6 |
| Builder-verifies items are tasks | Yes: items 1 to 14 of spec §7 map to Tasks 2, 6, 10 to 13d, 21b, 22; finding 3 for the pids item |

## Verified assumptions (read in the worktree)

- `docker/Dockerfile.sandbox` already installs `fonts-dejavu` and has the three `COPY` lines the spec says the office Dockerfile must repeat; `docker/sandbox-requirements.txt` pins `reportlab==5.1.2` and the other libraries R1 lists.
- `agent_runtime.py` has `_sandbox_config`, `_plan_slot`, `_attach_file_tools`, `file_prompt_block`, `file_switches`, `stage_rows`, `persist_output`, and the line numbers the plan cites are close (stream_turn around 1245 to 1275).
- `SandboxConfig` has `backend`, `office_tmpfs_mb` and `with_persisted_output(office_tmpfs_mb=...)` with the formula the spec quotes (`max(memory,512)+output+office+work`).
- `agent_tools.py` already lists `office_recalculate`, `office_render`, `office_convert` in `RESERVED_TOOL_NAMES`, has `file_format_guide_tool(office=...)`, `FILEOP_TIMEOUT_S = 30` and `TOOL_TIMEOUT_S = 60`; the `file_guides/*.md` already carry `{{office}}` sections including `office_recalculate` in `xlsx.md`.
- `fileops/dispatch.py` has `MUTATING_OPS = {"write","edit"}`; `kernel.py` line 221 holds the literal tuple the plan replaces with `MUTATING_FILEOPS`.
- `ErrorKind` has `IMAGE_MISSING`, `RESOURCE_LIMIT`, `CONTAINER_ERROR`, `BACKEND_UNAVAILABLE`, `INVALID_ARGS`, `CODE_ERROR`, `TIMEOUT`, the kinds the spec maps to.
- Syscall and constant tables in R7/R8 and Task 9/10 are correct: x86_64 and aarch64 numbers for `ptrace`, `process_vm_*`, `socket`, `socketpair`, `seccomp`; audit arch values; `SECCOMP_RET_KILL_PROCESS`; `RET_ERRNO`; `PR_SET_NO_NEW_PRIVS = 38`; Landlock syscalls 444 to 446; right-bit masks per ABI; attr sizes 8/16/24.
- The spec's reason for confining the child (Landlock checks `REMOVE_DIR` on the parent of the removed directory, which the ruleset does not grant) is correct.

## Unverified or wrong assumptions

- Wrong or ambiguous: the plan's `parse_simulation` regex (finding 1); "the four `fonts-dejavu-*` packages the base image already carries" as part of the 190-package reconciliation (finding 2).
- Unverified, correctly left to builder tasks: LibreOffice 25.2 registry key paths; filter strings; whether `AF_NETLINK`, `/proc` or `/tmp` are needed under confinement; Docker default seccomp allowing `landlock_*` under `--cap-drop ALL`; `docker exec --user` with `--cap-drop ALL` and `no-new-privileges`; the Debian tracker result; cgroup `oom_kill` behaviour on a real container.
- Unverified and not covered by a task: the OOM check relies on `/sys/fs/cgroup/memory.events` being readable inside the container (cgroup v2 with a private cgroup namespace). Task 21b proves it on this host only; see finding 10 for the fallback on other hosts.
