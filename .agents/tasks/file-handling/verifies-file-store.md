# Builder-verifies: file store (area e)

| Item | Test | Result |
|---|---|---|
| 1 Alembic head | `alembic heads` / `alembic history` | one head `c4a9e1f7b3d6`; `b5d1f7a2c9e4` below it (model-catalog merged) |
| Suite baseline (no -x) | `pytest unit_tests/ -q -m "not docker"` after Task 1 | 1511 passed, 13 skipped, 43 deselected, 0 failed (228.98 s). Run after the Task 1 change; the change adds 7 tests, so the pre-change count is 1504 passed |
| Task 2 S3 version delete and copy | `test_storage_versions.py` (12 tests, fake client) | pass; full suite 1523 passed, 13 skipped, 43 deselected, 0 failed |
| Task 3 fileops validators | `test_fileops.py` (27 tests incl. lying count, patched cd_offset, fake EOCD in comment, stdlib-only scan) | pass; full suite 1550 passed, 13 skipped, 43 deselected, 0 failed |
| Task 3 review fix (Zip64 locator) | `test_fileops.py` (30 tests; locator count, precheck with ZipFile patched to raise, prepended data) | 2 new tests failed first, now pass; full suite 1552 passed, 1 failed (test_health_db_reports_ok needs the hosted DATABASE_URL, environmental in a worktree without .env), 13 skipped |

| Task 3 fix round (is_macro_enabled) | corrupt, truncated or encrypted `[Content_Types].xml` raises `zip_invalid` (3 tests) | failed first, now pass |
| Task 4 file_sniff | `test_file_sniff.py` (36 tests; import error seen first) + `test_fileops.py` | pass; full suite 1592 passed, 13 skipped, 43 deselected, 0 failed |
| Task 5 library allow-list and entry points | `test_files_documents.py` + `test_document_import.py` (6 new failing first, now pass; 30 total) | full suite 1601 passed, 1 failed first (test_google_import placeholder `b"docx-bytes"`, fixed with `minimal_docx()`; 1 test touched, no assertion changed), 13 skipped, 43 deselected |
| Task 6 settings, 410 exception, pins | `test_settings.py` (2 new, failed first: AttributeError, ImportError; now pass) + `test_repo_hygiene.py`; `import openpyxl, defusedxml` prints `3.1.5 0.7.1` | full suite 1603 passed, 13 skipped, 43 deselected, 0 failed |
| Task 7 models and migration R2 | \`test_chat_file_models.py\` (9 tests; ImportError seen first) + \`test_schema_parity.py\` + \`test_llm_profile_input_modalities.py\` | pass. Head before: one head \`c4a9e1f7b3d6\`; revision \`d9e2b6a4c8f1\` chains on it. Scratch DB \`mokinjay_fh_verify\` (dropped): upgrade head, downgrade -1, upgrade head all succeed. Full suite 1612 passed, 13 skipped, 43 deselected, 0 failed |
| Task 8 chat_files service core | `test_chat_files_service.py` (59 tests; collection error / 8 / 13 failed first per commit group, now pass) + storage, sniff, fileops, models, parity, settings, library tests (205 passed) | pass |
| Task 9 sweeper | `test_file_sweeper.py` (18 tests; collection error seen first, incl. two sweeps at once and sweep plus user delete on expired rows without blocking) + health, playground sessions, workspaces, files documents | pass; full suite 1689 passed, 13 skipped, 43 deselected, 0 failed |

- Task 10: library delete writes StoragePurge in the same transaction as the row delete and schedules purge_in_background(get_storage()); no builder-verifies item. Ran test_library_purge, files, sweeper, storage, fileops, sniff, chat_file, import, schema_parity: 236 passed.
- Task 10 fix: workspace delete now purges via StoragePurge (2 new tests in test_library_purge.py, failed first). Ran test_library_purge, test_workspaces, test_superuser_workspace_access, test_schema_parity, test_file_sweeper: 45 passed, 1 failed (test_delete_workspace_with_a_connection_and_models: LLM_ENCRYPTION_KEY unset in the worktree env; fails identically with my change stashed).
| Task 12 table preview worker | \`test_file_previews.py\` (14 tests; collection ImportError seen first, then pass; DOCTYPE workbook rejected: openpyxl read-only raises ParseError, mapped to PreviewRejected) | full suite 1721 passed, 13 skipped, 43 deselected, 0 failed |
| Task 13 preview worker limits (item 8) | /tmp measurement script via build_table_preview, defaults | a 2.32 s/2.29 s CPU/69 MB; b (200k rows) 5.13 s/5.10 s CPU/81 MB; c (10 MiB CSV) 0.08 s/82 MB; all pass, defaults kept, no commit |
| Task 14 chat-files router | `test_chat_files_router.py` (38 tests; all failed first with the route absent, then pass) | full suite 1759 passed, 13 skipped, 43 deselected, 0 failed |
- Task 14: delete calls require_active, so a second delete or a delete of an expired row answers 410 (spec R11). Preview answers 415 before reading bytes, to save a storage round trip. file_headers star form uses the stored filename unsanitised-but-percent-encoded (CR/LF become %0D%0A).
| Task 15 save to library | `test_chat_files_save.py` (20 tests; all failed first with the route absent, then pass) + router and service tests (117 passed) | full suite 1778 passed, 13 skipped, 43 deselected, 1 failed (`test_health_db_reports_ok`: 503, the worktree has no `.env` and the default database `agentbuilder` is not reachable; unrelated to this change). Run with a throwaway `LLM_ENCRYPTION_KEY` in the shell env (unset in the worktree) |
- Task 15: save_to_library reuses routers.files._safe_filename (imported at module top; no import cycle). Unknown name null uses the chat file name; "" and blanks are 400 name_required. A missing source object answers 404 Stored file, a copy failure 500.
| Task 16 chat upload route and session delete | `test_chat_upload.py` (21 tests; 19 failed first with the route absent, then pass) + playground, public API, chat-files, sweeper, library and schema-parity suites | 236 passed, 0 failed |
- Task 16: the upload route reads the body in 1 MiB chunks and refuses above the largest per-type cap (`file_too_large`) before sniffing. `delete_session` marks files and deletes the session in one commit, then schedules `purge_in_background`.

## Task 17: B2 lifecycle backstop CLI
- Fake-client tests: 6 rules (3 per prefix, none under workspaces/), only supported keys, show never puts, apply puts, CLI refuses the filesystem backend, lifecycle key pair used only when both halves are set. 9 passed.
- Live B2 acceptance of the three-rule shape is checked in Task 18 (opt-in).

## Task 18: B2 scratch-bucket verification (item 6)
- test_b2_scratch.py (8 opt-in tests, marker b2). Not run: no scratch bucket supplied; all skipped with that reason. Item 6 (live B2 acceptance of version delete, copy, the three-rule lifecycle shape, presign disposition and range) stays open until the owner supplies a scratch bucket. Test 4 (browser fetch after PutBucketCors) is not applicable: bytes go through FastAPI.
- Run with scratch bucket: export MOKINJAY_B2_SCRATCH_BUCKET, _ENDPOINT, _KEY_ID, _KEY (and _LIFECYCLE_KEY_ID, _LIFECYCLE_KEY) in the shell, then pytest unit_tests/test_b2_scratch.py -q -m b2 -s.
| Task 19 steering, decision log, regression gate | full backend suite; `-k "public or api_key"`; isolation run; schema parity; alembic heads | 1808 passed, 21 skipped, 43 deselected, 1 failed (test_health_db_reports_ok, environmental: no .env in worktree); 57 passed; 36 passed with no bogus-DB error; parity pass; one head d9e2b6a4c8f1; /v1 grep empty |

## Summary by builder-verifies item
| Item | Status |
|---|---|
| 1 Alembic head, one linear chain | done: one head `d9e2b6a4c8f1` on `c4a9e1f7b3d6`; scratch-DB upgrade/downgrade/upgrade ok; parity passes |
| 6 Live B2 (version delete, copy, lifecycle shape, presign) | NOT RUN: no scratch bucket supplied; `test_b2_scratch.py` (8 opt-in tests) skipped. Fake-client coverage only |
| 8 Preview worker limits | done: measured (Task 13), defaults kept |

## Whole-area pass
- Full backend non-docker suite: 1809 passed, 21 skipped, 43 deselected, 0 failed (300 s). No standing `test_builtin_tools.py` failures appeared.
- All 19 plan tasks done (Task 19 commit `de3f384`).
