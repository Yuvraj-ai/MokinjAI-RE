# Builder-verifies: sandbox hardening (area a)

Host: Docker 29.10.1, kernel 7.3.6-3-cachyos, cgroup v2, image `mokinjay-sandbox:1`.

| Item | Test | Result |
|---|---|---|
| V1 pids value | `test_pandas_workload_stays_well_under_the_pids_limit` (thread samples `pids.current` plus `pids.peak`) | peak 26 of 256; default stays |
| V2 EFBIG | `test_write_past_fsize_raises_efbig_and_the_kernel_survives` | EFBIG raised, next job ran |
| V3 nproc vs host uid | `test_host_uid_task_count_delta_stays_far_below_nproc` | baseline 1620, max 1678, nproc 4096; stays. Host already runs ~1,600 tasks as uid 1000; nproc 999 broke `exec` |
| V4 exec inherits hardening | `test_docker_exec_inherits_the_hardening` | CapEff 0, NoNewPrivs 1, nofile and nproc as spec |
| V5 daemon flags | `test_daemon_spec_round_trip_is_applied_by_docker` | `docker inspect` shows PidsLimit, CapDrop ALL, no-new-privileges, three ulimits, /app/office tmpfs. Remote host not reachable: owner one-liner in decisions log |
| V6 seccomp | `test_no_new_privs_and_seccomp_filter_are_on`, `test_default_seccomp_blocks_io_uring_informational` | Seccomp 2; io_uring_setup rc -1 errno 1 (EPERM) |
| V7 nofile peak | `test_nofile_peak_under_a_pandas_workload` | 20 of 1024 |
| V7 shm | `test_shm_holds_a_multiprocessing_shared_array`, `test_shm_limit_is_enforced_with_file_writes` | 32 MiB segment filled and read by a forked worker; file writes end at 64 MiB (ENOSPC) |
| V8 /app/office | `test_office_tmpfs_mounts_when_configured` | mount created on the read-only root, noexec,nosuid,nodev, 8192k, writable; LibreOffice check is area d |
| Output caps | unit tests plus `test_output_caps_layer_two_drops_extras_and_special_files`, `test_collect_returns_regular_files_beside_a_fifo` | symlink, FIFO, hard link, device skipped; caps hold; sorted; one WARNING |

Mutation checks (each failed the matching test, then restored): `--cap-drop`, nproc ulimit, `--pids-limit`, tmpfs options (explicit `exec`), `LANG` env pair, output caps.

## Gates

- `./venv/bin/python -m pytest unit_tests/ -q -m "not docker"`: 1446 passed, 13 skipped, 0 failed (baseline 1390 passed).
- `MOKINJAY_SANDBOX_DOCKER=1 ./venv/bin/python -m pytest unit_tests/test_sandbox_docker_backend.py unit_tests/test_sandbox_hardening_docker.py unit_tests/test_sandbox_image.py -q -m docker`: 42 passed, 1 failed. The failure, `test_a_job_that_exceeds_the_memory_limit_is_not_a_code_error`, fails identically on base `eca3c18`.
- `docker ps -aq --filter label=mokinjay.sandbox=1`: empty. `git diff eca3c18 HEAD --stat -- backend/app/routers/public.py backend/app/services/public_*.py`: empty.
- No migration, no frontend change, no `.env` touched.

## Owner actions

Update the remote sandbox host's code and image and run the one-line Docker flag check from the decisions log. Raise `SANDBOX_ULIMIT_NPROC` if the dev uid runs more than about 3,000 tasks.
