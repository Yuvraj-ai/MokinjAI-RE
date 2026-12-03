# Chat image upload path (area i): build review

Reviewed `c1be5f3..HEAD` in `.worktrees/file-handling` (20 commits, 47 files) against the area (i) spec, plan, decision log and brief. Suites were not re-run; the coder's recorded results (commit messages and `verifies-chat-image-upload.md`) were read: backend 2468 passed / 0 failed (baseline 2307), frontend 400 passed, build ok, lint equal to baseline, one Alembic head unchanged.

Images are now accepted in the Playground chat. Each is decoded in a CPU/memory/wall-limited worker, the original is stored untouched, and a metadata-free resized copy goes to the model as a standard content block. Earlier images are resent each turn and replaced by notes near the compaction threshold, chat documents and generated files are staged into `/app/data`, and the composer UI sends `attachment_ids`. The change follows the spec closely, and the TDD record (failed-first runs, mutation checks) is present in every commit.

Watch for: nothing blocking. Two low-severity notes below.

**Verdict**: APPROVED

## High-level view

The worker is isolated properly: Pillow and `limited_worker` only, a decoder allow-list, an explicit pixel cap on the first frame plus Pillow's bomb error promoted from warning, ENOMEM mapped to a limit, and a host-side frame parser that treats a malformed answer as a crash. The original bytes are stored as uploaded and only the stripped copy reaches a model.

Sending is validated twice (router, then inside the `stream_turn` transaction) with 400 codes, and linking happens in the same transaction as the user message. A failure before commit leaves the files unsent, and a `sandbox_busy` refusal deletes the message so the `ON DELETE SET NULL` foreign key unlinks them. All of it is gated by `file_features`, which `/v1` never passes.

History and threshold replacement are pure functions with bounded downloads. The composer uploads sequentially, clears the strip only once the turn is past the point a refusal can unlink files, and routes both thrown and SSE errors through one mapping.

<details>
<summary>Issues (2)</summary>

1. **Coded-error branch is broader than named** (possible, low) — `stream_turn` treats any `AppException` raised inside the generator with `file_features` on as a bare-code user error (WARNING, no traceback, `code` set to the detail). Today only the attachment checks raise it there; a future `AppException` with a prose detail would be reported as a code. Consider narrowing to `BadRequestException`.
2. **Live image token cost not measured** (confirmed, informational) — no provider key was available, so `IMAGE_TOKENS_ESTIMATE_BY_PROVIDER` stays empty and the 85-token default drives the threshold. The verifies file records this; measure when a key is available.

</details>

<details>
<summary>Details</summary>

### Worker and host wrapper

`image_worker.py` matches R2 step for step, including MPO via the JPEG decoder, alpha detection including palette transparency, and 16-bit grayscale scaling. `image_processing.py` maps worker limit kills to `ImageRejected("limit")` and crashes or unreadable frames to `ImageProcessingFailed`, with the concurrency semaphore around `run_worker` so queueing does not eat the worker's wall clock. No application secret reaches the worker (recorded test).

### Upload route and error codes

The image branch order is as specified: sniff, switch/model check, size gate, worker, two writes, insert, commit. Failure cleanup removes both objects. `image_type_not_supported` is consulted only after `sniff_family` raised, so renamed executables keep `type_mismatch`. 422 `image_rejected` uses a new `UnprocessableException`.

### Attachment validation and linking

`prepare_attachments` shares its filter with `link_attachments`, so the pre-check and the locking link cannot drift. Limits are read from settings at call time. The second run inside `stream_turn` happens before rows are added, so a changed switch stores nothing. Not tested beyond the recorded cases: two concurrent sends naming the same ids (the `with_for_update` in `link_attachments` is the guard).

### History, replacement and staging

`media_history` keeps stored message content unchanged and puts notes on the model side only. `fit_media_to_threshold` terminates because a candidate always exists when the loop continues. Staging shares one 20-file cap between uploads and generated files, the older-files sentence is added to the system prompt, and `_sandbox_config` clamps sizes to `MAX_FILE_BYTES`.

### Hard constraints

No file under `public`/`api_key` changed, no migration was added (one head), no file was deleted, and no secret-like string was added. `docs/` is untouched in the worktree. The 6 new `/v1` regression tests pin that history, `attachment_ids` and candidate selection are inert without `file_features`.

### Frontend

Uploads run one at a time with a generation counter that drops late results after a session switch; object URLs are revoked on removal, reset and unmount. Send is blocked while an upload runs. SSE error events and thrown errors both go through `knownProblem`/`problemCode`. A user message with no text renders no empty bubble.

</details>

<details>
<summary>File map</summary>

Backend: `config.py` (image settings), `image_worker.py`, `image_processing.py` (new), `chat_files.py` (image branch, attachment checks, stage candidates, history files), `file_sniff.py` (unsupported image detection), `media_history.py` (new), `agent_runtime.py` (link, blocks, history, staging, coded errors), `routers/playground.py` and `schemas/playground.py` (`attachment_ids`), `utils/errors.py` (422), `requirements.txt` (pillow). Frontend: `api/playground.ts`, `lib/chatUploads.ts`, `hooks/useComposerAttachments.ts`, `ComposerAttachments.tsx`, `ThreadPane.tsx`, `PlaygroundPage.tsx`. Plus tests and four steering files. Full diff: `git diff c1be5f3..HEAD` in `.worktrees/file-handling`.

</details>
