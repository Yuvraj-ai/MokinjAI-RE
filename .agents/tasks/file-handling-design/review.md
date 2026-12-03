VERDICT: CHANGES_REQUESTED

I reviewed the whole design (774 lines) against the decision log, the code and the research reports. I did not edit any file or re-run suites.

**Check 1, decision log.** Every decision is present. All Deferred and Not-chosen items are listed in §2.2. `/v1` and API keys are untouched, and §5.2 plus a regression test enforce that. I found no staging or release labels. The deviations are listed as findings 1 to 3.

**Check 2, code and reports.** Most citations hold. The deviations are findings 4 to 7.

**Check 3, ambiguity.** The per-area structure is complete. Findings 3, 4, 5 and 7 are the ambiguities a builder would trip on.

## Findings

**1. MEDIUM. The chat-upload allow-list does not match the log's Document upload list.**
- Location: area e, "Two allow-lists, kept apart", and area i, "Documents uploaded in chat".
- The doc defines `CHAT_UPLOAD_MIME_TYPES` as the library list plus PPTX plus images, and says this matches the log's list.
- The library list (`services/uploads.py`) includes `application/json`, so JSON becomes a chat document type. The log's Document upload list is DOCX, XLSX, PPTX, PDF, CSV, TXT, MD. JSON is not in it.
- Fix: remove JSON from the chat-upload list, or list JSON as a separate "Choice made here" item for the owner and delete the "matching the log" claim.

**2. MEDIUM. The sniff on the library route changes library behaviour the log did not decide.**
- Location: area e, "sniff … for txt, md, csv and json: strict UTF-8, no NUL bytes, `json.loads`", applied to `routers/files.py`.
- The log asks for a magic-byte check against the allow-list, so a renamed file is rejected.
- Strict UTF-8 and JSON parsing on the library route would newly reject Latin-1 CSVs and malformed JSON that library users upload today. Cloud imports are not covered, which makes the rule inconsistent.
- Fix: on the library route, enforce only that the sniffed family matches the allow-listed type (PDF, ZIP/OOXML, image signatures, and text with no NUL bytes). Put the UTF-8 and JSON gates only on the chat-upload path and on generated-file validation. Otherwise move the library change to an owner question.

**3. MEDIUM. Owner-visible additions are scattered through the doc and not consolidated.**
- The "Choice made here" lines appear in about 12 places, and the log says nothing may be added.
- These change what users see, and the owner needs one place to confirm them:
  - Refusing macro-enabled and encrypted files (area d).
  - Keeping delivered files after an errored or cancelled run (area b).
  - Dropping generated `.xlsm` and encrypted files, the `macro_file` and `encrypted` reasons.
  - The 10-documents-per-message cap.
  - A `DELETE` route for unsent uploads.
  - The library sniff (finding 2).
  - The migration data step that flags existing hosted rows "inputs not confirmed" (area g). It is not labelled as a choice.
- Fix: add a §10.3 table of every "Choice made here" item with its default, and label the area g data step as one.

**4. MEDIUM. The `encrypted` and `macro_file` `not_delivered` reasons have no validation rule.**
- Location: area b, the "Kernel-side reason" set versus the "Validation inside the sandbox" list.
- Neither list defines how an output file is judged encrypted or macro-enabled, so the reasons are unreachable or undefined.
- Fix: add the detection rules (an encrypted OOXML container is an OLE/CFB file with an `EncryptionInfo` stream; a macro file has `vbaProject.bin` or an `.xlsm`/`.docm`/`.pptm` content type). Or remove both reasons.

**5. MEDIUM. The attachment limits in the chat request are undefined.**
- Location: area i, step 4: "`attachment_ids` (max length 10 images plus the document cap)".
- The document cap is not stated in area i. The log sets only 10 images per message, and the 10-document figure is a choice (finding 3).
- Fix: state the field validator exactly, for example `max_length=20`, plus a server check of at most 10 `category="image"` and at most 10 `category="document"`, each failing with 400 `too_many_attachments`. Say which one the 10-document cap is.

**6. MEDIUM. Which chat uploads are staged to `/app/data` each turn is ambiguous.**
- Location: area i, "Documents uploaded in chat", `_stage_files`.
- The doc stages "the session's non-expired document uploads". It does not say whether this includes uploads with `message_id IS NULL`, uploads linked to earlier messages, or uploads deleted mid-turn.
- It does not say whether the file count and total bytes are capped. `SandboxConfig.tiered` raises `ValueError` above `MAX_FILE_BYTES`, so a cap matters.
- Fix: stage only non-deleted, non-expired `origin="chat_upload"`, `category="document"` rows in this session that are linked to a user message, including earlier turns. Cap the staged count at 20. The tier uses the largest single file, and the per-file `MAX_FILE_BYTES` check returns 400 at upload.

**7. MEDIUM. The office profile permission scheme does not do what the doc claims.**
- Location: area d, "Permission scheme (one, chosen)".
- The kernel (uid 1000) creates `/app/office/<job>/` with mode 0777. The launcher creates `profile/` (0700, uid 10001) inside it.
- uid 1000 owns the job directory, so it can pre-create, rename or replace `profile/` there. A leftover thread or process from an earlier call can race the launcher or win the `mkdir`. The sticky bit is on `/app/office` only, not on the job directory.
- The "cannot edit that profile" claim therefore fails.
- Fix: the launcher creates the profile directly under the sticky parent as `/app/office/<job>.profile` (0700, owned by 10001). The sticky bit then stops uid 1000 from removing or renaming it. Pre-create nothing under it from uid 1000.
- Also make the launcher refuse a symlinked `in/` or `out/` (`lstat` check) before it applies Landlock.
- Also name the "private temp directory" the Landlock list refers to, for example `/app/office/<job>.tmp`. The location is currently undefined.

**8. MEDIUM. The memory reservation for the office image with persistent output is undefined.**
- Location: area b "Memory consequence" and area d, "`budget.py` reserves the larger figure".
- The doc does not say what "the larger figure" is the larger of.
- A persist run holds roughly 200 MiB of output tmpfs, plus `/app/office` at 128 MiB, plus `/app/work`, plus LibreOffice RSS (190 to 230 MB measured).
- The existing tiers (`TIERS` in `backends.py`) start at 256m and 64 MB tmpfs.
- Fix: state the formula. `memory_mb = max(tier_memory, 512) + output_tmpfs_mb + office_tmpfs_mb + work_tmpfs_mb`, with `output_tmpfs_mb = output_cap_mib + margin`. Say that `SlotRequest` reserves this figure, and add a unit test for it.

**9. NIT. Attachments to `/v1`-created sessions.**
- Location: area e, upload route.
- `ChatSession.api_key_id` marks `/v1` sessions, which have an exfiltration guard.
- Fix: reject uploads to sessions with `api_key_id IS NOT NULL` (404), and test it.

**10. NIT. The `fsize` limit wording.**
- Location: area a, risks, "SIGXFSZ in model code".
- Python ignores SIGXFSZ at startup, so a write over `fsize` fails with `OSError` (EFBIG) instead of killing the process.
- Fix: reword it, and add the check to "Builder verifies".

**11. NIT. Parity detail for `chat_files`.**
- Location: §5.1.
- "NOT NULL default false" and "default 0" for `purge_pending` and `purge_attempts` do not say whether they are server defaults.
- `test_schema_parity.py` compares them column by column.
- Fix: state `server_default=false` and `server_default=0` in both the model and the revision.

**12. NIT. Where `fileops` lands on the import path.**
- Location: area b, `COPY ... /app/fileops`.
- The kernel is launched as `python <KERNEL_PATH_IN_IMAGE>` through `docker exec`. The doc does not say how `fileops` is found.
- Fix: say the kernel script directory is on `sys.path`, or add `PYTHONPATH=/app` to the environment allow-list.

## Verified assumptions
- **Alembic chain:** `d7b2e9a4c6f1`, then `a3c8e5f1b7d2`, then `b5d1f7a2c9e4`. The head is `b5d1f7a2c9e4`. `model-catalog` has merged, no such worktree exists, and the log's parent revision is stale.
- **Sandbox command:** `_run_command` has no `--ipc` flag. The tmpfs mounts are `/app/work` and `/app/output` at mode 1777, with `--user` and `--read-only` set.
- **Kernel contract:**
  - `Kernel._dispatch` knows only `python` and `tool`.
  - `_reset_directories` empties the output and inputs directories every job.
  - `JobRequest` has `kind`, `tool_name` and `tool_args`.
  - `MAX_FRAME_BYTES` is 16 MiB.
  - `collect_outputs` uses `docker exec tar` and `extractall(filter="data")`.
- **Instabox:** `_spec_fields` and the daemon `_container_spec` carry the logical fields, so new fields must be added on both sides.
- **Runtime:**
  - `agent_runtime.py` has `build_tools` (l.211), the attach condition (l.333), `_system_prompt` (l.376), `_attachment_name` (l.443), `_sandbox_config` (l.501) and `_plan_slot` (l.526).
  - `stream_turn` is at l.780, and history is built as plain `HumanMessage`/`AIMessage` at l.975-980.
  - Compaction is not read anywhere.
- **Models and schemas:**
  - `_GROUPS = ("limits","prices")` and `SourceGroup` match the doc.
  - `default_window` is a blob key read separately.
  - `langchain_card` copies only the fields the doc lists.
  - `image_inputs` and `image_tool_message` are unread in `backend/app`.
  - The LangChain profile has both flags (true for gpt-4o, claude-sonnet-4-5 and gemini-2.5-pro).
- **LangChain:** `langchain-core` is 1.7.7, `TOOL_MESSAGE_BLOCK_TYPES` includes `image`, `_format_output` keeps block lists, and `count_tokens_approximately(tokens_per_image=85)` exists.
- **Other code and reports:**
  - `requirements.txt` has no Pillow, openpyxl, defusedxml or pypdf.
  - `ALLOWED_UPLOAD_MIME_TYPES` has no PPTX or images.
  - `delete_session` is at `playground.py` l.327.
  - `PlaygroundChatRequest` rejects blank content.
  - The CSP is a meta tag restricting `img-src` only.
  - ADR-011 exists in steering.
  - OFFICE figures (186 packages, +498 MB, 25.2.3.2, 190 to 230 MB RSS) and ISOLATION findings (`--ipc none` breaks `multiprocessing`, default seccomp denies `io_uring`) match.

## Unverified or wrong assumptions
- **Wrong:** "uid 1000 cannot edit the LibreOffice profile" (finding 7).
- **Wrong:** the chat-upload list "matches the log's Document upload list" (finding 1).
- **Unverified, correctly marked as builder-must-verify:**
  - `OOXMLRecalcMode`/`ODFRecalcMode` and the macro-off registry keys.
  - Docker's default seccomp allowing the `landlock_*` and `seccomp` syscalls under `--cap-drop ALL`.
  - `docker exec --user` under `no-new-privileges`.
  - Whether the daemon forwards `kind="fileop"`.
  - `image_tool_message` behaviour per provider, especially OpenAI chat completions. The profile says true, but real acceptance is untested.
  - The B2 behaviours.
- **Unverified and not marked:** the Python SIGXFSZ behaviour (finding 10), and how the kernel finds the `fileops` package (finding 12).
