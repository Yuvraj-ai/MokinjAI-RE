# Review: sandbox hardening (area a), spec and plan

Reviewed: spec `2026-11-26-file-handling-sandbox-hardening-spec.md` and plan `2026-11-26-file-handling-sandbox-hardening.md` against the design (Area (a), §5.3, §9, §10.3), the decision log ("Sandbox hardening (5)", Design review follow-up 12) and the brief. Code claims were checked in `.worktrees/file-handling` (base `eca3c18`).

A review file from an earlier pass was on disk (2 MEDIUM, 5 NIT: SharedMemory SIGBUS, uid 61234 socket, `extractfile` mock, hard-link wording, nproc in the pids test, `create` builds the spec once, mutation checks). Each of those is closed in the current text. This pass is a fresh read and overwrites that file.

**Verdict: CHANGES_REQUESTED** (0 HIGH, 2 MEDIUM, 6 NIT).

## Findings

### 1. MEDIUM: `test_command_never_weakens_isolation` fails by construction
Where: plan Task 5, `test_command_never_weakens_isolation`; spec R3.
The test asserts that none of `--privileged`, `--cap-add`, `seccomp=unconfined`, `apparmor=unconfined`, `--pid`, `--userns`, `--device` appears in `" ".join(c)`. The command contains `--pids-limit 256`, and `--pid` is a substring of `--pids-limit`, so the assertion fails on the first run for a reason unrelated to isolation. The builder would have to guess the intended check.
Fix: test tokens, not the joined string.
```python
FORBIDDEN_FLAGS = {"--privileged", "--cap-add", "--pid", "--ipc", "--userns", "--device"}
assert not [t for t in c if t.split("=", 1)[0] in FORBIDDEN_FLAGS]
joined = " ".join(c)
assert "seccomp=unconfined" not in joined and "apparmor=unconfined" not in joined
```
Use the same token check in the `--ipc` assertion of `test_dev_shm_tmpfs_and_no_ipc_flag`, and word R3 in the spec as "no argument equals one of these flags (with or without `=value`)".

### 2. MEDIUM: the "double the default" rule contradicts the hard-coded thresholds in the tests
Where: plan Task 10 (V1, V7 tests and Step 5), Tasks 5, 7, 8; spec §7 V1/V7 rule.
The rule says that if a measured peak exceeds half its limit, the builder doubles the default. The tests that would trigger it assert fixed numbers: `peak < 128`, `peak < 512`, `SHM_WRITTEN_MIB in (63, 64)`, `size=65536k`, `1024`/`4096` from `ulimit`, `(1024, 1024)` and so on. After a doubled default those tests still fail (for example pids peak 150 against `< 128`), and the rule's own measuring test blocks it. Step 5 names only `test_settings_defaults` as the test to update.
Fix: make the thresholds derive from the configured value, and list what Step 5 updates.
- `assert peak < spec.pids_limit // 2`, `assert peak < spec.ulimit_nofile // 2`, expected shm MiB from `spec.shm_mb` (`in (spec.shm_mb - 1, spec.shm_mb)`), `size=<shm_mb * 1024>k`.
- Take expected rlimit and `ulimit` values in the Docker tests from the spec object, not literals.
- Step 5: "update the literal defaults in `test_settings_defaults`, `test_command_has_three_ulimits` and `test_command_has_pids_limit_from_spec` (only if it uses the default), then the same commit".

### 3. NIT: the `pids.current` fallback is not a peak
Where: plan Task 10 `test_pandas_workload_stays_well_under_the_pids_limit`.
`pids.current` read after the workload finishes is near the idle count, so the fallback would pass trivially and mislead the V1 decision. `pids.peak` exists on cgroup v2 with kernel 6.1 or newer (this host: kernel 7.3.6, cgroup2fs; the root cgroup has no `pids.peak` but a container cgroup does).
Fix: when `pids.peak` is missing, sample `pids.current` every 10 ms in a background thread during the workload and report the maximum; or skip with a reason.

### 4. NIT: Task 4 rewrites `DockerBackend.collect_outputs` but runs no Docker test
Where: plan Task 4 Step 4.
The staging directory and `extractall` are removed here, yet the first run against a real container is Task 5 Step 4. Fix: add the `-m docker` run of `test_sandbox_docker_backend.py::...::test_generated_files_come_back_to_the_host` to Task 4 Step 4.

### 5. NIT: Task 4 is large for one TDD task
Where: plan Task 4.
It touches six production files and five test files over four collection paths in one commit. Fix: split into 4a (`_collect_files` and `SubprocessBackend`, `DockerBackend._read_output_stream`) and 4b (Instabox client and daemon, including `RemoteSession.output_caps`), each with its own failing test run and commit.

### 6. NIT: low-`nproc` test starts the container without creating the bind-mount directories
Where: plan Task 7 `test_fork_loop_stops_at_a_low_nproc_with_high_pids_limit`.
`start()` runs `os.makedirs` on `host_ipc_dir` and `host_data_dir`. A direct `_run_command()` run does not, so Docker creates them root-owned inside `tmp_path`, and pytest's cleanup then warns or fails. Fix: `os.makedirs(spec.host_ipc_dir)` and `os.makedirs(spec.host_data_dir)` before `docker run` in that test.

### 7. NIT: no test that `ContainerSpec` and `SandboxConfig` defaults equal the settings defaults
Where: spec R9 ("defaults equal the settings defaults"); plan Task 1.
`test_settings_defaults` pins the settings, and `test_command_has_three_ulimits` pins the ulimits, but nothing pins `shm_mb`, `pids_limit`, `output_max_*` between the three declarations. Fix: add `test_spec_and_config_defaults_match_settings` comparing the eight values from `Settings.model_fields`, `SandboxConfig()` and a default `ContainerSpec`.

### 8. NIT: Task 11's `/v1` check uses `git diff main`
Where: plan Task 11 Step 2.
If main moves, `git diff main -- backend/app/routers/public.py` shows main's own changes in reverse. Fix: `git diff eca3c18 HEAD --stat -- backend/app/routers/public.py backend/app/services/public_*.py` (the recorded base), and add a line that the final report lists the remote-daemon one-liner from V5 as an owner action.

## Verified Assumptions

- `DockerBackend._run_command` is the single place for isolation flags (docker_backend.py l.186); it currently has no cap, pids, ulimit, `noexec` or `/dev/shm` flags. `ContainerSpec` and `SandboxConfig` are frozen dataclasses with defaults after `labels`, so appended fields keep every existing construction working; `dataclasses.replace` re-runs `__post_init__`.
- `start()` launches the kernel with `sh -c "exec python ... > kernel.log 2>&1"`; the `env -i` change is one string. The sandbox image has no `ENV` lines of its own (base python:3.12-slim), so the allow-list drops nothing the image sets beyond `PATH`/`LANG`, which are re-supplied.
- `collect_outputs` today extracts with `extractall(filter="data")` into `host_root/collected`, then calls `_collect_files`; `_collect_files` opens every walked name with `open()` and follows symlinks (R10 describes a real gap). Existing tests expect names without `./` (`report.csv`), which `read_tar_capped` preserves by stripping the prefix.
- `InstaboxBackend.collect_outputs` already rejects absolute and `..` names with `SandboxError(CONTAINER_ERROR)`; `_spec_fields` carries nine keys and no hardening fields; the daemon `_container_spec` uses `or` defaults and does not convert `ValueError`. `create_session` already maps `InvalidSession` to 400 and `store.create` cleans up (root removed, admission released) on any exception, so the planned conversion works.
- The daemon `/outputs` handler builds the tar from `session.backend.collect_outputs()` with no cap; `RemoteSession` has no caps field.
- The kernel binds its socket without chmod (kernel.py l.135), so the earlier uid-61234 objection stands and the plan's direct `_run_command` approach is right.
- `JobRequest(kind="python", code, timeout)` and `KernelResponse.status/stdout` exist as the plan uses them. `test_the_upload_ceiling_matches_the_sandbox_ceiling` is in `test_sandbox_tiers.py`. 95 MiB = 99,614,720.
- Design coverage: all eight flags of the design table, the settings of §5.3 for area a, layer 2 of the caps in four paths, the `office_tmpfs_mb` field and flag, `_spec_fields` carrying fields, the unit and Docker test list of the design, and the builder-verifies items (EFBIG, nproc vs host UID, exec inheritance, daemon Docker flags, pids and shm and ulimit measurements, seccomp with informational `io_uring`). Hand-offs to areas b (layer 1) and d (LibreOffice pids, `noexec` with the real profile) are stated and match the design.
- No decision reopened. Nothing from Deferred or Not chosen is built (no custom seccomp, gVisor, per-session uid, `--ipc none`). `/v1`, API keys, migrations, frontend: none touched; the Alembic chain is not involved. Steering edits in Task 11 are state-only.

## Unverified / Wrong Assumptions

- Wrong: the `--pid` substring check (finding 1).
- Wrong in effect: fixed numeric thresholds against a rule that changes the limits (finding 2).
- Unverified, cannot be verified from here: the remote Instabox host's Docker CLI. The plan records the one-line owner command; acceptable, listed in finding 8 for the final report.
- Unverified: `--tmpfs /dev/shm` on a `--read-only` root and a mountpoint for `/app/office` on the read-only root. The plan tests both (Tasks 8) and defines the fallback; no change requested.
- Unverified: the pandas workload fits in the default 256m container (Task 10). The builder will see an OOM and adjust the workload; no change requested.
