# Folder delete purges every version

Folder delete (`DELETE /folders/{id}?force=true`) no longer calls the hide-only `S3Storage.delete_file`. It now adds one `StoragePurge` row per document key before the row deletes, in the same transaction, then queues `purge_in_background`. The sweeper reaches `delete_all_versions`, as `delete_document` and workspace delete already do. The attached-files check and its 409 are untouched.

Watch for: nothing blocking. One cosmetic line-number slip in the report (nit, confirmed).

**Verdict**: APPROVED

## High-level view

The change is about 13 lines in `routers/files.py`. Purge rows are added after the attached and name-confirmation guards, so a refused delete writes none. The best-effort byte delete after commit is gone, so a crash after commit can no longer orphan bytes: the purge row survives and the sweeper retries it.

Two tests were added to `test_library_purge.py`, written first (the commit records 2 failed, then passed; full suite 2730 passed, 24 skipped, 0 failed; not re-run here). One checks one pending purge row per document and no `delete_file` call. The other checks `delete_all_versions` runs and the object is gone. The existing `test_an_attached_file_blocks_even_a_forced_folder_delete` still covers the 409 and was not modified.

No migration was added. The commit is a single change on `file-handling`, the worktree is clean, and nothing is merged or pushed. The decisions doc has a "Build-time calls (folder delete fix)" subsection recording the fix. That doc is gitignored, so it is correctly not in the commit.

<details>
<summary>Issues (2)</summary>

1. **Report line number (nit, confirmed)**: the report cites `files.py:389` for `_persist_document`; the call is at line 390. Optionally correct it.
2. **Attached-block test does not assert zero purge rows (nit, confirmed)**: the existing 409 test passes, but nothing asserts a refused delete writes no `StoragePurge` row. The guard order in the code makes this true. Optionally add the assertion.

</details>

<details>
<summary>Details</summary>

### Caller audit

An independent grep of `delete_file` in `backend/app` finds: `routers/files.py:390` (`_persist_document`, rollback of a failed upload commit), `services/document_import.py:115` (`_delete_quietly`, import rollback), and the definitions in `storage/base.py:35`, `filesystem.py:43`, `s3.py:71` plus the filesystem delegate at `filesystem.py:50`. The report lists all of them with the right disposition. The two real callers are rollback paths for objects that never had a committed row, which the brief says stay. No other path deletes user data through `delete_file`.

### Ordering guarantee

Purge rows are added after the attached check, the `force` check and the name check, and committed together with the document and folder deletes. If the commit fails nothing is queued. The background task only speeds up the sweep; correctness rests on the committed rows.

</details>

<details>
<summary>File map</summary>

- `backend/app/routers/files.py`: folder delete writes StoragePurge rows, queues purge, drops the delete_file loop.
- `backend/unit_tests/test_library_purge.py`: two folder-delete tests.

Full diff: `git diff edcb0c7...HEAD` in `.worktrees/file-handling`.

</details>
