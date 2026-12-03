# Builder-verifies: office image (area d)

Start commit: see `office-image-start.txt`.

| Item | How | Result |
|---|---|---|
| Baseline suite | `pytest unit_tests/ -q -m "not docker"` before Task 1 code | 2468 passed, 21 skipped, 0 failed, 92 deselected |
| Task 1 package-lock tests | `pytest unit_tests/test_office_package_lock.py` (red: collection error, no module; green) | 11 passed |
| Task 2 lock test | `pytest unit_tests/test_office_package_lock.py` (red: lock file missing; green) | 12 passed |
| Closure simulation (items 1-4) | `apt-get install -s --no-install-recommends` calc+writer+impress+fonts on python:3.12-slim-trixie | 190 packages, no Java/UNO-python; Calc only 167 |
| Installed image | `docker build -f docker/Dockerfile.sandbox-office`; dpkg, pip freeze, `which java` | 277 dpkg packages, no java/jre/jdk, pip freeze equals pinned requirements incl. reportlab==5.1.2, LibreOffice 4:25.2.3-2+deb13u12, 1.23 GB |
| Debian security tracker | source libreoffice, trixie column | open: CVE-2026-12679, CVE-2026-10481, CVE-2026-63271, CVE-2026-5202 |
| Task 3 tests | `pytest test_office_settings.py test_office_package_lock.py`; `-m docker test_office_image_docker.py` after `build.sh 1` (red: image_tag missing, label/tag test failed) | 14 passed; 8 passed. Tags `1` and `1-lo25.2.3-2-deb13u12` share image id, label equals dpkg version |
| Task 4 settings tests | `pytest test_office_settings.py` red (7 failed: missing settings/config fields), then with hardening, memory-formula and backends tests | 67 passed |

## Task 9: seccomp deny-list
- test_office_launcher.py: 46 passed (15 new, seen failing first).
- Real-kernel check (host, outside Docker): after install_seccomp(), socket(AF_INET) fails with errno 97, AF_UNIX works, ptrace returns EPERM. The first real run exposed EFAULT: a plain int pointer passed through ctypes is truncated to 32 bits. Fixed with c_void_p and pinned by a test.

## Task 10: Landlock, confinement switch, default seccomp
- test_office_launcher.py: 73 passed (27 new, seen failing first).
- Builder-verifies item 6 (spec section 7): `test_office_launcher_docker.py::test_default_seccomp_allows_the_confinement_syscalls` passes in the office image under `--cap-drop ALL --security-opt no-new-privileges=true --user 10001:10001 --read-only`: Landlock ABI >= 1 reported, `prctl(NO_NEW_PRIVS)` returns 0, `install_seccomp()` succeeds (Docker's default profile allows `seccomp`), `ptrace` fails with EPERM, `socket(AF_INET)` with EAFNOSUPPORT, AF_UNIX works, a Landlock ruleset of `/usr /lib /probe /proc` makes `/etc/hostname` unreadable (PermissionError) while an unloaded stdlib module still imports. No custom seccomp profile is needed.
- Host: kernel 7.3.6-3-cachyos.

## Task 11: launcher in the image, first conversions (confinement off)
- Lock drift: trixie moved; `docker/office-packages.lock` regenerated with owner approval (added libharfbuzz-subset0, libmd4c-html0, libmd4c0; removed liborcus-0.18-0, liborcus-parser-0.18-0; 191 packages, no Java, no UNO bridge). Exact-lock gate unchanged and passes on the rebuild.
- Installed LibreOffice: `4:26.8.3.1-0+deb13u1` (`soffice --version`: LibreOffice 26.8.3.1). Tags `mokinjay-sandbox-office:1` and `:1-lo26.8.3.1-0-deb13u1`, same image id. The old `1-lo25.2.3-2-deb13u12` image was removed.
- Area (a) hand-off, noexec with the real LibreOffice profile: `/app/office` mountinfo shows `noexec,nosuid,nodev` and `size=131072k`, and all seven conversions below succeed with the profile and tmp on that noexec tmpfs. No exec from the profile is needed.
- OSL pipe: needs a writable `/tmp` or `/var/tmp`; `TMPDIR` is ignored (checked with `TMPDIR`, `TMP`, `TEMP`, `XDG_RUNTIME_DIR`, all fail on the read-only root; a `/tmp` tmpfs made it work). Resolved with `/var/tmp -> /app/office/.lo-pipe` (launcher-owned, 0700). No new mount.
- Builder-verifies item 5 (flags and filter strings): every `soffice` flag and filter in `lo_launch.py` was accepted unchanged.
- Wall time per job (launcher, confinement off, small fixtures, including soffice start): render_pdf docx 1.5 s, xlsx 1.4 s, pptx 1.7 s; recalculate xlsx 1.4 s (XLOOKUP 30, SUMPRODUCT 5500, 1/0 gives #DIV/0!); convert doc->docx 1.4 s, xls->xlsx 1.4 s, ppt->pptx 1.3 s. After each job `/app/office` holds only the job tree (profile, tmp and pipe dir removed).
- Runs: `pytest test_office_launcher.py` red (21 failed: no `JobPaths.pipe`), then 78 passed; office unit files 161 passed; `-m docker test_office_image_docker.py test_office_launcher_docker.py` red (no launcher or lo user; pipe error), then 14 passed; full `-m "not docker"` suite 2629 passed, 22 skipped, 0 failed (no standing failures in test_builtin_tools.py this run).
- pids: not measured in this task (Task 21b).

## Task 12a: registry keys (macros off, link updates off)
- Key discovery: parsed `/usr/lib/libreoffice/share/registry/main.xcd` in the image (LibreOffice 26.8.3.1). All five `REGISTRY_ITEMS` paths and names exist unchanged: `Office.Common/Security/Scripting` `MacroSecurityLevel` (default 2, we set 3) and `DisableMacrosExecution` (default false, we set true); `Office.Calc/Content/Update` `Link` (default 2, we set 2); `Office.Calc/Formula/Load` `OOXMLRecalcMode` and `ODFRecalcMode` (default 1, we set 0). No change to `lo_launch.py`, so no rebuild.
- No Basic engine in the image: no `libsblo*` or `libbasprov*` under `/usr/lib/libreoffice/program` (only `libscriptframe.so`). The installed set (libreoffice-core, -calc, -writer, -impress, -draw, -base-core) has no script provider, and the script providers are on the stop-rule list. So no document macro can run here at all. The auto-run fixture (`make_autorun_ods`, Basic module plus `dom:load` listener) did not fire even with macro security 0 (direct `soffice`, measured), so a positive control is impossible. `test_autorun_macro_fixture_fires_with_macros_enabled` asserts the fixture really fires only if a Basic engine is ever installed; `test_the_image_has_no_basic_engine` pins the fact. `test_autorun_macro_does_nothing_under_the_launcher` passes (no marker, exit 0).
- External link: headless LibreOffice did not refresh the link even with `Link` 0 (always), macro security 0, `OOXMLRecalcMode` 0, tried with an ods target, an xlsx target, relative and absolute paths: A1 stayed 42 in every case. LibreOffice does recognise the link (it writes `xl/externalLinks/externalLink1.xml` back). No positive control exists; `test_external_link_keeps_its_cached_value` passes (A1 == 42 after `recalculate`) and pins the observable guarantee. The key stays as defence in depth.
- Red step: the new tests passed at first run apart from the control (the keys in `REGISTRY_ITEMS` were already right); the control failed first, which is how the missing Basic engine was found.
- Runs: `test_office_launcher.py test_office_launcher_docker.py test_office_image_docker.py` 97 passed. Scratch containers: none left.

## Task 12b: recalculation with macros off, hyperlinks surviving
- `test_recalculate_fills_cached_values_with_macros_off`: SUM=60, XLOOKUP=20, SUMPRODUCT=140, `1/0` = `#DIV/0!` all cached after `recalculate` under the launcher; `MacroSecurityLevel` is 3 and `DisableMacrosExecution` true in `REGISTRY_ITEMS`. Passed on the first run (regression test: the registry keys were already right). Recalculation works with macros off and no extra package, so the decision gate did not trigger.
- `test_hyperlinks_survive_the_round_trip`: xlsx keeps the external target `https://example.com/a` (sheet rels) and `Sheet2!A1` location; odt to docx keeps the external relationship and a `w:hyperlink` with `w:anchor`. No loss, so no info message (builder-verifies item 10 holds).
- Runs: `test_office_launcher_docker.py` 9 passed, 1 skipped (Basic-engine control, by design); `test_office_launcher.py` + `test_office_package_lock.py` 90 passed. No scratch containers left.

## Task 13a: trace helper
- `trace_paths.py` (stdlib) parses successful path/exec calls from strace, ignores `/app/` paths, reduces bulk /usr,/lib,/opt subtrees (depth-3 dir, threshold 5 files) and keeps /etc exact. 4 new tests failed first, then 94 passed (launcher + lock tests). No image change, no docker run, no containers created.

## Task 13b: traced Landlock path lists, conversions under `required`
- Trace: scratch container `office-scratch-trace` (root, SYS_PTRACE, seccomp unconfined, strace installed there only; removed). Seven jobs (render docx/xlsx/pptx, recalculate xlsx, convert doc/xls/ppt) all exit 0 under strace with confinement off. `trace_paths.py` gave 255 read entries; reduced by hand into `READ_PATHS` (`/usr`, `/proc`, `/etc/fonts` dir, 8 exact /etc files, `/sys/devices/system/cpu/online`, `/var/cache/fontconfig`), `EXEC_PATHS` (soffice wrapper, oosplash, soffice.bin, dash, basename, dirname, grep, ls, sed, uname, python3, ld.so) and `DEVICE_PATHS` (`/dev/null`, `/dev/urandom`).
- `/proc`: soffice.bin opens `/proc/self/maps`, `/proc/version`, `/proc/filesystems`, `/proc/sys/vm/overcommit_memory`; `/proc/self` resolves per process, so `/proc` is granted read-only (spec R8). No successful AF_NETLINK call in any trace.
- Helper gap: `trace_paths.parse_trace` skips `<unfinished ...>` execve lines (ls, sed were found by reading the raw trace); the reducer does not collapse `/lib/x86_64-linux-gnu/*.so` (depth 3). Both handled by hand; the helper is a dev tool.
- Red: the two new `required` docker tests failed with `PermissionError: /usr/bin/soffice` on empty lists; green after the lists and an image rebuild (passed first run, no list iteration needed).
- Runs: `test_office_launcher.py` + `test_office_package_lock.py` 94 passed; `-m docker test_office_launcher_docker.py test_office_image_docker.py` 22 passed, 1 skipped (Basic control, by design). No scratch containers left.

## Task 13c: confinement probes
- The probe runs the launcher's own `child_confinement("required", ...)` as uid 10001 and records what works before it (write to /app/work, read /app/kernel.py and /etc/hostname, AF_INET socket) so each denial afterwards is the confinement's doing. After it: ptrace EPERM, AF_INET EAFNOSUPPORT, AF_NETLINK denied, AF_UNIX works, reads of /app/kernel.py, /etc/hostname and /etc/shadow raise PermissionError, writes to /app/work, the job in/ dir and another file in /app/office raise PermissionError, writes to out/ and the profile dir work.
- Netlink: Task 13b conversions pass with AF_NETLINK denied, so no change to `lo_launch.py` and no info message.
- Red step: none possible (regression tests of already-correct behaviour; the before-confinement controls take the place of a mutation check). Passed on first run on the existing image.
- Runs: `-m docker test_office_launcher_docker.py test_office_image_docker.py` 24 passed, 1 skipped (Basic control, by design). No scratch containers created.

## Task 13d: permission scheme and exec capabilities
- Tests: umask 0 leaves out/ files 0666 and dirs 0777 and uid 1000 can rm -rf the job; a pre-made <job>.profile symlink to /app/work and a pre-made <job>.tmp directory make the launcher exit 79 with /app/work unchanged and no soffice process; uid 1000 cannot mv/rm/rmdir/touch/ln over a 0700 launcher-owned dir in the sticky /app/office; exec_as(10001) shows CapEff 0 and NoNewPrivs 1 (builder-verifies item 8 holds); a docx with an external image link to 10.255.255.1 converts under required confinement in under 30 s with exit 0.
- Red step: none possible (regression tests of already-correct behaviour). One test bug fixed on the way (job ids must be 16 hex characters, else exit 64).
- Observation: the Task 13c probe leaves job 0123456789abcdef plus .profile/.tmp in the shared /app/office of the module box, so the 13d tests assert on their own job names only.
- Runs: test_office_launcher.py + docker files (launcher, image) 111 passed, 1 skipped (Basic control, by design). No scratch containers created.

## Task 14 (office_prepare)
No builder-verifies item belongs to this task. Unit tests only (23 in test_office_fileops.py); the group run `-k "office or fileops or sandbox"` gave 770 passed, 1 skipped. No docker run. The baked image is stale for fileops/office.py until the next `bash docker/office/build.sh 1` (Task 15 rebuilds before its docker run).

## Task 15 (office_finish, office_cleanup, dispatch wiring)
- Tests: 14 new in test_office_fileops.py (37 total) plus test_fileops_dispatch, test_sandbox_kernel, test_sandbox_persist_kernel: 85 passed. Group run `-k "office or fileops or sandbox"`: 783 passed, 1 skipped, 1 error (test_chat_send_attachments needs a database here; 15 errors with or without this change).
- Red step: 14 failed first (no finish/cleanup, no MUTATING_FILEOPS). A real bug found on the way: temp names ending in .tmp make openpyxl refuse the file, so the temp keeps the extension.
- No builder-verifies item belongs to this task. No docker run (the launcher is simulated; the image is rebuilt in the next docker-touching task).

## Task 16 (render)

No builder-verifies item belongs to this task. Unit-level evidence only: 7 new render tests (red then green); the real pypdfium2 rasteriser is exercised in Task 21a.

## Task 17 (run_office)

No builder-verifies item belongs to this task. 8 new session tests (red then green) with a recording fake backend; real exec_as is covered in Task 21a.

## Task 19 (image selection and sizing)

No builder-verifies item belongs to this task. Unit evidence: 17 new tests in test_office_tools.py (red on collection, then green), including the two-office-jobs budget queue test (carried finding 6). Standing failures unrelated to this change: test_playground_router_passes_file_features_true and test_v1_session_cannot_receive_uploads fail identically on the base commit (LLM_ENCRYPTION_KEY not set in this environment).

## Task 21a (end-to-end tool tests)

No builder-verifies item belongs to this task. Six end-to-end tests on the real office image pass (recalculate, convert with a staged library input, render with JPEG blocks and the blank refusal, timeout cleanup then a working next call, two serialised calls, dropped-feature clause). They found one defect, fixed test first: the office error kind was an enum member and printed as "Tool error (ErrorKind.TIMEOUT)"; it is now the plain string "timeout".

## Task 21b (OOM, signal, large workbook, pids)
- Tests (docker, real office image): test_oom_of_soffice_is_reported_as_resource_limit (container memory 160m, `Tool error (resource_limit)`, passes: the Task 6 oom_kill check works on a real container); test_signal_killed_child_names_the_signal (probe copy of the launcher whose soffice_argv is `sh -c "kill -SEGV $$"`, `Tool error (code_error)` with `killed by signal 11`, no job directory left); test_large_workbook_fits_the_office_budget; test_pids_peak_per_office_application[writer|calc|impress]. No red step possible (regression tests of Task 5/6 behaviour that already held); no product code changed.
- Builder-verifies item 11 (large workbook, 140000 rows x 10 random floats, 18,958,455 bytes = 18.1 MiB, cap 20 MiB): wall 36.5 s for the whole recalculate call; memory.peak 431 MiB of 920 MiB (47%); pids.peak 49; /app/office tmpfs peak 121 MiB of 128 MiB (sampled once a second; tight, the input copy, converted output and profile all sit there); office_prepare 0.0 s; office_finish 8.2 s (the 8 s scan included) against the 30 s FILEOP_TIMEOUT_S, so no explicit larger timeout was added. Asserts: memory.peak < 90% of the limit, pids.peak < 256, tmpfs peak < size, prepare and finish < 20 s. OFFICE_INPUT_MAX_BYTES stays 20 MiB.
- Carried finding 3 (pids): pids.peak per job: Writer render 13, Calc recalculate 27, Impress render 13, large Calc 49 (includes the xlsxwriter-free recalculation only). The office default of 256 is more than 5x the highest peak (twice the peak would be 98), so the limit is not raised.
- Fixture note: the large workbook is built with xlsxwriter constant_memory and tmpdir /app/output because its temp file does not fit the 64 MiB work tmpfs.
- Runs: test_office_tools_docker.py + test_office_session.py: 24 passed. No scratch containers left.

## Task 22 (builder-verifies record and host facts)
- Host: kernel 7.3.6-3-cachyos; LSM capability,landlock,lockdown,yama,bpf; kernel.io_uring_disabled=0; Landlock ABI 11 (launcher in the office image); Docker 29.10.1; runc 1.5.3.
- Image: 191 locked packages, 1.25 GB, LibreOffice 4:26.8.3.1-0+deb13u1. All thirteen spec section 8 calls and section 7 items 1 to 14 recorded in the decisions log under Build-time calls (office image, Task 22). No code changed; no commit; no info message (no owner-visible change). No scratch containers left (label filter empty).

## Task 23 (steering, /v1 check, full gate)
- Steering updated (structure, tech, product, conventions, architecture-decisions, project-status); no dates or 40-hex hashes in the added lines.
- Gate in the worktree (LLM_ENCRYPTION_KEY set to a throwaway Fernet key in the shell only; the worktree has no .env): `pytest unit_tests/ -m "not docker"` 2727 passed, 24 skipped, 1 failed (test_health_db_reports_ok, 503: no reachable app database from the worktree, environmental, no code involved). No test_builtin_tools.py failures this run.
- Docker (MOKINJAY_SANDBOX_DOCKER=1; image rebuilt with build.sh 1): office image, launcher, tools plus hardening, file tools, fileops, file guides: 111 passed, 1 skipped (Basic-engine control, by design).
- test_repo_hygiene + test_schema_parity 4 passed; alembic heads: one head a3f7c1d9e582; `git diff --stat <area start>..HEAD -- backend/alembic` empty.
- /v1: no file under backend/app matching public|api_key changed since the area start; `-k "public or api_key"` 62 passed, 2 skipped.
- Cleanup: no containers with label mokinjay.sandbox=1 or name office-scratch; only mokinjay-sandbox-office:1 and its -lo26.8.3.1 tag remain from this area (plus base mokinjay-sandbox:1).
