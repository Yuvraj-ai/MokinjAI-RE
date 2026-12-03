# File store (area e): review of spec and plan

Reviewed: spec `docs/superpowers/specs/2026-11-26-file-handling-file-store-spec.md`, plan `docs/superpowers/plans/2026-11-26-file-handling-file-store.md`.
Against: design `...-file-handling-design.md` (Area (e), §5.1, §5.3, §5.4, §9, §10.3), decision log `...-decisions.md`, owner brief `.agents/tasks/file-handling/brief.md`.
Code checked in the worktree `.worktrees/file-handling/backend` (head `62723f0`, Alembic head `c4a9e1f7b3d6`).

**Verdict: CHANGES_REQUESTED** (1 HIGH, 2 MEDIUM, 5 NIT).

## Findings

1. **HIGH. `zip_entry_count` walks the central directory from a different place than `zipfile` reads it, so the entry-count guard can be bypassed.** Where: spec R5 (`zip_entry_count`: "takes `cd_offset` and `size_cd`, and walks the central directory"), plan Task 3 Step 3, spec R6 and Task 4 (`content_family` opens the zip with `zipfile` after the count passes), Review Focus item 8.
   Python's `zipfile` ignores the stored `cd_offset` when it locates the directory. It computes `concat = eocd_location - size_cd - cd_offset` and reads from `cd_offset + concat`, which is `eocd_location - size_cd`. I confirmed this in the venv: a 50-entry zip with `cd_offset` patched to 0 still lists all 50 names. The spec's walker starts at the raw `cd_offset`. An attacker sets `cd_offset` to a region of `size_cd` bytes that holds a few records with very large extra fields (a small, valid walk) while the bytes just before the end record are the real directory with hundreds of thousands of entries (a 20 MiB upload holds about 450,000 46-byte records). The walker reports a small count, `zipfile.ZipFile` then builds every `ZipInfo` in the API process. The spec's own acceptance criterion ("an end-record count that lies must not bypass the entry limit", design-level Review Focus 8) is therefore not met for a lying offset. The end-record choice is also unspecified: `zipfile` takes the last `PK\x05\x06` in the final 65,557 bytes (`rfind`), and the spec says only "finds the EOCD".
   Fix, in R5 and Task 3 Step 3: select the end record with `data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))` (the record `zipfile` uses), then start the walk at `eocd_pos - size_cd` and ignore `cd_offset` for the walk (return `None` if that start is negative, and also `None` when `cd_offset` differs from `eocd_pos - size_cd`, which makes prepended-data files `zip_invalid`; state that choice). The walk must end exactly at `eocd_pos`; a mismatch returns `None`. Add to Task 3: `test_zip_entry_count_ignores_a_lying_central_directory_offset` (a 20,000-entry zip with the end record's `cd_offset` patched to point at a small benign block, `zipfile.ZipFile` monkeypatched to raise: the count is above `MAX_ZIP_ENTRIES` or `None`, and `zip_precheck` raises `FileOpsError`), `test_zip_entry_count_uses_the_last_end_record` (a fake end record inside the zip comment), and a sniff test with the same bytes (`content_family == "binary"`, `FileTypeError type_mismatch` when declared DOCX).

2. **MEDIUM. The sweeper holds row locks across the B2 calls, and the concurrency test is built to avoid the case it claims to prove.** Where: spec R16 ("Step 1 UPDATE ... One commit at the end of the batch ... two at once is safe"), plan Task 9 Step 1 `test_two_sweeps_at_once_do_not_purge_the_same_row_twice` and Step 3.
   Step 1 is a bulk `UPDATE` of every expired, unmarked row. Step 2 then calls `delete_all_versions` (network) before the single commit. Every row touched by step 1 stays row-locked for the whole purge. A second sweeper's step 1, and a user `DELETE /chat-files/{id}` on any of those rows, blocks until the first commit, holding a pool connection. `SKIP LOCKED` in step 2 never gets a chance on expired rows because step 1 blocks first. The test avoids this on purpose (the plan text says the row is "NOT yet expired ... so B's step 1 does not touch it"), so the realistic case (two sweeps, expired rows, which is also what the 900 s loop plus a background purge produce) has no test. Safe, but not concurrent, and the claim "two at once is safe" is only tested for the easy case.
   Fix: commit step 1 in its own transaction before step 2 (`await db.commit()` after the `UPDATE`), and commit after each row in step 2 (or each key pair), so locks last one row's purge. Change the test to seed expired, unmarked rows, run sweep A until it is inside `delete_all_versions`, run sweep B and assert B returns without waiting for A (use `asyncio.wait_for(sweep_b, 5)`), then release A and assert one `delete_all_versions` call per key. Add `test_a_user_delete_is_not_blocked_by_a_running_sweep`.

3. **MEDIUM. A user-initiated library delete path is left on hide-only `delete_file` and the spec does not record it.** Where: spec R17 and §6 (which lists only the upload and import rollback paths), plan Task 10, plan Task 19 Step 2.
   `backend/app/routers/workspaces.py` line 139 (workspace delete) calls `get_storage().delete_file(key)` for every library document. On versioned B2 that only hides the bytes under `workspaces/`, and the spec states there is no lifecycle rule on that prefix. The owner's answer to Q2 and the user's request for this area are that library deletes use the complete-delete path. The design names `delete_document`, but the workspace delete is the same class of event (the owner removes library files) and is not covered by the "rollback" exception the spec records. Silence leaves the coder to guess and leaves hidden bytes with no backstop.
   Fix, choose one and write it in R17 and a Task 10 step: (a) in `workspaces.py` insert one `StoragePurge(storage_key=key)` per key in the same transaction as the workspace delete (the table has no FK, so it survives the cascade) and schedule `purge_in_background`, with a test `test_workspace_delete_writes_purge_rows_for_library_objects`; or (b) add `workspaces.py::delete_workspace` to spec §6 beside the rollback paths with the same stated risk and one decision-log line. Do the same check for any other `delete_file(` caller (`grep -rn "delete_file(" app` shows `files.py` lines 258 and 381, `document_import.py` line 111, `workspaces.py` line 139) and list each in the spec.

4. **NIT. The baseline step uses `-x` with known standing failures.** Plan Task 1 Step 1 runs the whole suite with `-x`, which stops at the first of the known `test_builtin_tools.py` failures, so the recorded passed, skipped and failed counts are incomplete and Task 19 Step 4 compares against nothing useful. Fix: drop `-x` in Task 1 Step 1.

5. **NIT. The autouse isolation fixture returns a fresh `MemoryStorage` per `get_storage()` call.** Spec R21, plan Task 9 Step 3. A test that uploads through one router call and reads through another, without its own patch, would see an empty store on the second call. Fix: create one `MemoryStorage` per test inside the fixture and return that same instance from every patched `get_storage`, and expose it as a fixture (`memory_storage`) the new tests can request.

6. **NIT. A scope addition is not in the design and not in the decision-log list.** The `PREVIEW_WORKER_CONCURRENCY` semaphore and the 503 `preview_busy` answer (spec R4, R13, Task 12, Task 14) are not in design §5.3 or §5.4. The spec admits the setting name is new, but the 503 status is a new taxonomy row. Fix: add one line to the Task 19 Step 2 decision-log list ("preview worker concurrency cap and 503 `preview_busy` added; not in the design") so the owner can overrule.

7. **NIT. The `/v1` untouched check can match test fixture files.** Plan Task 19 Step 3 greps the whole diff for `public|api_key|agent_runtime`. Task 5 Step 4 may legitimately edit any fixture with placeholder bytes, for example in `test_public_api.py` or `test_api_key_agent_access.py`, and then the "prints nothing" criterion fails for a harmless reason. Fix: restrict the grep to `backend/app` (`git diff <start> HEAD --name-only -- backend/app | grep -Ei 'public|api_key|agent_runtime'`) and state that a fixture change in those tests must be listed in the commit message.

8. **NIT. The `storage_purges` partial index has a name in the plan but not in the spec.** Plan Task 7 asserts `ix_storage_purges_pending`; spec R3 only describes the index. Fix: name it in R3.

## Requirement coverage (design Area (e), log decisions 4 and 5, Previews, Save to library, Q2, Q5, §5.1, §5.3, §5.4, §9, §10.3)

| Requirement | Where covered | Status |
|---|---|---|
| Key layout, three builders, ids only | R1, Task 1 | Covered |
| `delete_all_versions` (exact key, paginated, batch 1,000, verify, absent key), `copy_file`, ADR-011 note | R2, Tasks 1, 2, 19 | Covered |
| `chat_files`, `storage_purges`, indexes, defaults, one linear Alembic revision, parity | R3, Task 7 | Covered (finding 8 is naming only) |
| Settings, 30 days, caps 20/50/10 MiB, sweep interval, table caps | R4, Task 6 | Covered |
| Two allow-lists, two rule sets, library type check only, chat strict, JSON not a chat type, GIF not in library | R6, R7, Tasks 4, 5 | Covered |
| Chat upload route, `api_key_id` 404, agent from session, seam for area h | R8, Task 16 | Covered |
| Link to message, all-or-nothing | R9, Task 8 | Covered |
| Endpoints, status 404/410, headers, CSP `sandbox` only on text previews, 415 | R11, R12, Task 14 | Covered |
| Table preview in a limited worker, caps, `note` | R13, Tasks 11, 12 | Covered |
| Save to library by server-side copy, 409, 410, 400, size gate, copy removed on failure | R14, Task 15 | Covered |
| `persist_generated_files` and `files_delivered` payload built, wiring left to area b | R15, Task 8 | Covered |
| Delete DB-first, `purge_pending`, retrying sweeper, session delete, library delete via `storage_purges` | R16, R17, Tasks 9, 10, 16 | Covered with findings 2 and 3 |
| Lifecycle backstop on the two prefixes only, three rules, CLI, `--show` default | R18, Task 17 | Covered |
| Unsent uploads removed only by expiry, user delete, session delete (§10.3 item 5) | §6, Tasks 14, 16 | Covered |
| §9 item 1 (heads), item 6 (B2 tests, scratch bucket), item 8 (worker limits) | R20, Tasks 1, 7, 13, 18 | Covered; "not run" path recorded without stopping |
| Steering and decision-log updates, state only | R20 item 5, Task 19 | Covered |

## Checks asked for

- **No decision reopened.** Confirmed. The spec's ten resolved readings (§2) pick between statements the design makes, none overrides a log decision. Two readings depart from the design text and are labelled: the declared type is ignored for chat uploads (design: "recorded in metadata", but §5.1 has no column), and sniff runs before the switches (design order needs the category first). Both are acceptable and recorded.
- **Deferred and Not chosen not built.** Confirmed. No audio or video, no DOCX/PPTX preview, no JSON chat upload, no typed edit tools, no client cache, no presigned URLs, no Range. The three presigned-URL checks in Task 18 are informational builder-verifies from design §9 and write no product code.
- **/v1 and API keys untouched.** Confirmed in the plan (Global Constraints, R19, Task 19 Step 3, and `stream_turn` gains no parameter), with finding 7 on the check's precision.
- **TDD tasks.** Tasks 1 to 12 and 14 to 17 give exact files, signatures, named tests with assertions, run commands with expected result, and commit commands. Tasks 13, 18 and 19 are verification and record tasks and have no failing test first, which fits their purpose. Task 8 holds three commit groups in one task with shared steps; the "Commit plan" paragraph makes the order clear.
- **Alembic.** Revision `d9e2b6a4c8f1`, `down_revision` read from `alembic heads` at build time. The worktree has one head, `c4a9e1f7b3d6` (parent `b5d1f7a2c9e4`), and no other revision references it. Model attributes and revision share a commit; the scratch-database upgrade, downgrade and upgrade run and `test_schema_parity.py` run are tasks (Task 7 Steps 5 and 6).
- **Builder-verifies as tasks.** §9 items 1, 6 and 8 are Tasks 1/7, 18 and 13. Other §9 items belong to other areas.

## Verified Assumptions

- Worktree Alembic head is `c4a9e1f7b3d6` with parent `b5d1f7a2c9e4`; only that file names it, so the chain is linear.
- `StorageBackend` is a `Protocol` with `upload_file`, `download_file`, `delete_file`, `exists` and `name`; `build_storage_key` is in `services/storage/base.py`; `S3Storage` has `_client` and `_is_missing`; `get_storage()` reads the settings with the explicit-versus-`AWS_*` rule the lifecycle section copies.
- `routers/files.py` has `_safe_filename` (line 62), `_header_safe_filename` (line 72), and `delete_document` with the "Orphaned object" log (lines 419 to 444); `uploads.py` has `enforce_size` and the comment "PPTX and HTML are deferred".
- `routers/playground.py` has `_load_session`, `_load_agent`, `delete_session`; `ChatSession.api_key_id` and `agent_id` exist and `agent_id` is NOT NULL.
- `unit_tests/conftest.py` defines a session-scoped `session_factory`, an autouse `clean_tables` that truncates every table in `Base.metadata`, and overrides only `get_db`, so R21's reasoning about background purges reaching the `.env` database holds.
- `main.py` has `lifespan` with `cleanup_loop`; `app/services/__init__.py` is a comment only, so the worker import-chain test is achievable; `app/services/workers/` does not exist yet and the plan creates it.
- `AppException`, `NotFoundException`, `BadRequestException`, `ConflictException`, `PayloadTooLargeException` exist; `GoneException` does not and Task 6 adds it.
- Python's `zipfile` reads the central directory at `eocd_location - size_cd` and ignores `cd_offset` (tested here, 50 of 50 names listed with `cd_offset` set to 0). This is the basis of finding 1.

## Unverified / Wrong Assumptions

- **Wrong:** spec R5 assumes the central directory begins at the end record's `cd_offset`. `zipfile` does not use it (finding 1).
- **Wrong:** spec R16 and plan Task 9 assume two concurrent sweeps with expired rows run in parallel. Step 1's bulk `UPDATE` serialises them (finding 2).
- **Unverified in this review:** openpyxl's use of defusedxml in `read_only` mode (the plan has a DOCTYPE test, so a failure shows at build time); whether an Office file with data prepended to the zip appears in practice (finding 1's fix rejects it); B2 acceptance of the three-rule lifecycle shape (Task 18, needs the owner's scratch bucket); the worker CPU and memory defaults (Task 13).
