# Sandbox hardening (area a): build review

Baseline `eca3c18`..HEAD, 9 commits, 16 files (+1445/-48). Reviewed against the spec, brief and decision log. Suites were not re-run; results are taken from the commit messages and `verifies-sandbox-hardening.md`.

`DockerBackend` now starts every container with `--cap-drop ALL`, `no-new-privileges`, a pids limit, three ulimits, `noexec,nosuid,nodev` tmpfs mounts (work, output, `/dev/shm`, optional `/app/office`) and a kernel start under `env -i` with five variables. A shared `output_caps.py` caps and filters collected outputs on the Docker, subprocess, Instabox client and daemon paths. The eight new spec fields reach the daemon with defaults for absent keys and tolerance for unknown ones. The Docker path no longer extracts the tar to disk. Each flag has a real-container test with recorded measurements and mutation checks.

Watch for: nothing blocking. Two minor hardening gaps (below), both outside the spec's acceptance criteria.

**Verdict**: APPROVED

## High-level view

The flags are built in one place, in the order the spec gives. Every flag and the env allow-list is covered by a unit test and a docker-marked test. The Docker tests measured the pids peak (26/256), nofile peak (20/1024), shm fill (64 MiB) and the host-uid task delta, and the defaults stay.

Output collection is one shared admission routine. The Docker path streams the tar and reads members directly. This closes the earlier extract-to-disk route and keeps symlink, hard-link, FIFO and device members out. The subprocess path now uses `lstat`, skips non-regular files and opens with `O_NOFOLLOW`, which fixes a pre-existing host-file read through symlinks.

Daemon plumbing is backward and forward compatible. Non-integer values, including `bool`, are refused with `InvalidSession`. A non-positive limit becomes a 400.

Constraints hold: `routers/public.py` and `public_*` are unchanged, no migration, no frontend, no `.env` change, no secrets in the diff, and no function was deleted (`_collect_files` keeps its name and gains an optional argument). The steering edits state current behaviour without dates or hashes.

<details>
<summary>Issues (3)</summary>

1. **Subprocess collection has a size race (possible, non-blocking)**: `_collect_files` admits on the `lstat` size but reads with `handle.read()` after opening. A file that grows between the two calls can exceed the byte cap, and there is no `fstat` check that the opened descriptor is still a regular file. The subprocess backend is documented as not an isolation boundary, so risk is low. Optionally bound the read to the admitted size and `fstat` after open.
2. **Daemon accepts any positive limit from a signed backend (possible, non-blocking)**: `_container_spec` refuses values below 1 but has no upper bound, so a compromised or misconfigured backend could request a huge `pids_limit` or `ulimit_nproc`. The daemon is HMAC-authenticated and the spec does not call for a ceiling. Consider daemon-side maxima later.
3. **Brittle office tmpfs insertion (confirmed, cosmetic)**: `_run_command` inserts the `/app/office` flag with `command.index("-v")` twice. It works today, but a future earlier `-v` flag would move it. Prefer building the list with the optional entry in place.

</details>

<details>
<summary>Details</summary>

### Flags and tmpfs

`_run_command` matches the spec's flag list and order. The tests assert exact option strings, absence of every weakening flag, and `docker inspect` of a daemon-spec round trip. The V3 finding that `nproc` 999 broke `exec` because the host uid already runs about 1,600 tasks is recorded, and the 4096 default plus the owner action to raise it are documented. The pids limit is the cap that bites.

### Output collection

`read_tar_capped` checks member names first (absolute or `..` raises `UnsafeOutputPath`). Docker turns that into `[]` plus a WARNING and Instabox turns it into `SandboxError(CONTAINER_ERROR)`, both as specified. Members that are not regular files are skipped before admission, so links and special files are never counted. Admission uses the header size, so an oversize member is skipped on the stream without being read. The daemon applies `cap_entries` again after the backend's own cap, which is redundant but keeps the HTTP contract independent of the backend. Results are sorted on every path. One WARNING per collection carries the counts.

Not tested: concurrent growth of a file during subprocess collection (issue 1), and a remote host with an older Docker CLI (recorded as an owner action).

### Verified results

The one failing docker test, `test_a_job_that_exceeds_the_memory_limit_is_not_a_code_error`, is recorded by the coder as failing identically on base `eca3c18`, with the cause explained in the commit message (`bytearray(600MiB)` is never touched). It is not a regression from this change.

</details>

<details>
<summary>File map</summary>

Full diff: `git diff eca3c18..HEAD` in `.worktrees/file-handling`.

- `backend/app/config.py`: seven new `SANDBOX_*` settings.
- `backend/app/services/sandbox/backends.py`: spec and config fields, validation, hardened `_collect_files`.
- `backend/app/services/sandbox/docker_backend.py`: flags, `env -i` start, streamed capped collection.
- `backend/app/services/sandbox/output_caps.py`: new shared cap logic.
- `backend/app/services/sandbox/instabox_backend.py`: spec fields, client-side caps.
- `backend/app/services/sandbox/daemon/store.py`, `daemon/app.py`: spec parsing and `/outputs` cap.
- `backend/unit_tests/*`: unit tests and the docker-marked hardening suite.
- `.kiro/steering/conventions.md`, `project-status.md`: current-state notes.

</details>
