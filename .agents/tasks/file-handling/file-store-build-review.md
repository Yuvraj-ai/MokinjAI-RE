# File store (area e): whole-area review

Reviewed `62723f0..HEAD` on the `file-handling` worktree (19 plan tasks, 58 files, +6412/-40) against the area spec, the plan, the design, the decision log and the brief. I read the code and the recorded results (commit messages, `verifies-file-store.md`) and did not re-run the suites.

The area delivers what the spec asks for: key layout and the two new storage operations (all-version delete, server-side copy), stdlib-only `fileops` validators, content sniffing, the widened library allow-list, `chat_files` and `storage_purges` with one linear migration, the chat upload route, the `chat-files` router with safe headers, the table preview worker, Save to library, `persist_generated_files`, the sweeper with library, session and workspace purges through `storage_purges`, and the B2 lifecycle CLI. The tasks fit together: every deletion path (library, session, chat file, workspace, expiry) records its intent in the database first and purges afterwards through one sweeper, which is idempotent and row-locked with `SKIP LOCKED`.

Hard constraints hold. `git diff --name-only` shows no `public`, `api_key` or `agent_runtime` file touched. No file is deleted. The Alembic chain is linear (`d9e2b6a4c8f1` on `c4a9e1f7b3d6`) and was verified on a scratch DB. `.env.example` carries only commented empty names, and no credential value appears in the diff.

Watch for: live B2 verification (builder-verifies item 6) was not run, so version delete, copy and the lifecycle rule shape are covered by fake-client tests only (confirmed; spec R20 item 3 allows this). No blocking defect found.

**Verdict**: APPROVED

## High-level view

Deletion is database-first everywhere. Library delete, workspace delete, session delete and chat-file delete commit a purge record or a `purge_pending` mark in the same transaction as the row change, then start a background sweep. A failed B2 call leaves a retryable row instead of an orphan.

Uploads are typed by content, not by the declared header. The library path uses the sniff as a type check only and keeps accepting Latin-1 CSV and loose JSON. Chat and generated files add strict text rules and the zip pre-check. Table previews run in a resource-limited subprocess with no application secrets.

Two gaps remain, both stated by the spec: objects of a workspace removed by cascade are covered only by the bucket lifecycle rules, which the owner has not applied, and live B2 behaviour is unverified.

<details>
<summary>Issues (4)</summary>

1. **Workspace-delete test isolation (possible, low)** — the autouse fixture in `conftest.py` patches `get_storage` in four modules but not `app.routers.workspaces`, which now schedules a purge too. A workspace-delete test with document keys that does not patch it by hand would build the real backend from the repo `.env`. Add `app.routers.workspaces` to the autouse list.
2. **Chat objects of a deleted workspace rely on lifecycle rules (confirmed, accepted by spec R16)** — `delete_workspace` purges library keys only; `chat-uploads/` and `generated/` objects of cascaded `chat_files` rows stay until bucket rules expire them, and the rules apply only after the owner runs `--apply`. Tell the owner in the final report.
3. **Live B2 checks not run (confirmed)** — item 6 (version delete, copy, the three-rule lifecycle shape including `ExpiredObjectDeleteMarker`) has fake-client coverage only. Run `test_b2_scratch.py -m b2` on a scratch bucket before applying rules to the real bucket.
4. **Import-time settings in `file_previews` (possible, low)** — `settings = get_settings()` and the semaphore are created at import, so settings overrides in tests do not reach them. No production effect.

</details>

<details>
<summary>Details</summary>

### Purge consistency across the delete paths

The library, workspace and session paths insert or mark their purge work in the same commit as the row delete, then schedule `purge_in_background(get_storage())`. The chat-file `DELETE` does the same with `purge_pending`. The sweeper handles both tables one row per transaction and excludes rows it already tried in the pass, so one failing key cannot starve the batch. Failures increment `purge_attempts` and escalate to ERROR from the fifth. Workspace delete is the only path that does not purge chat objects (issue 2): the `chat_files` rows vanish through the FK cascade, so nothing remains to purge from.

### Test isolation from the real database and bucket

`isolate_purge_side_effects` points `file_sweeper.async_session` at the test session factory and `get_storage` at a `MemoryStorage` in four modules (spec R21). `app.routers.workspaces` is not in that list (issue 1). The workspace tests that use keys patch it explicitly, so nothing leaked in the recorded runs.

### Preview worker and headers

`limited_worker` imports only the standard library, runs `-s -m` in a new session with a minimal environment, and kills the process group on timeout and on the output cap. The router maps rejected to 422, busy to 503 and crash to 500 as the spec says. Measured limits (2.3 s CPU and 69 MB for a capped workbook; 5.1 s and 81 MB for a 200k-row sheet) kept the defaults. Download is always an attachment. Text previews are `text/plain; charset=utf-8` under `Content-Security-Policy: sandbox`; images and PDF are inline without the CSP, as the spec allows. Table previews drop `Content-Disposition`. Every route carries `nosniff` and `no-store`.

</details>

<details>
<summary>File map</summary>

- `alembic/versions/d9e2b6a4c8f1_*`: `chat_files`, `storage_purges` and their indexes
- `models/chat_file.py`, `models/storage_purge.py`, `schemas/chat_file.py`: data model and API shapes
- `services/chat_files.py`: upload, generated persist, link, session mark, save to library
- `services/file_sniff.py`, `services/sandbox/fileops/`: type sniffing and stdlib validators
- `services/file_sweeper.py`: expiry and purge sweeps, loop started in `main.py`
- `services/limited_worker.py`, `services/workers/table_preview.py`, `services/file_previews.py`: table preview
- `services/storage/*`: key builders, `delete_all_versions`, `copy_file`, lifecycle CLI
- `routers/chat_files.py`, `routers/playground.py`, `routers/files.py`, `routers/workspaces.py`: endpoints and purge wiring
- `services/uploads.py`, `services/document_import.py`: wider allow-list and content check
- tests, `.env.example`, `requirements.txt` (openpyxl, defusedxml), steering files

Full diff: `git -C .worktrees/file-handling diff 62723f0..HEAD`.

</details>
