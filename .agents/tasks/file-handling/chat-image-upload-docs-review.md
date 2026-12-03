# Review: area (i) chat image upload, spec and plan

Documents reviewed:
- Spec: `docs/superpowers/specs/2026-11-26-file-handling-chat-image-upload-spec.md`
- Plan: `docs/superpowers/plans/2026-11-26-file-handling-chat-image-upload.md`

Checked against: design Area (i), §5.1 to §5.4, §9, §10.3; the decision log (Image limits, Upload checks 4d, Media history D, Design review follow-ups, Deferred and Not chosen); the owner's brief. I also read the worktree code the documents rely on (`agent_runtime.stream_turn`, `chat_files`, `file_sniff`, `limited_worker`, `routers/playground.py`, `ThreadPane.tsx`, `api/playground.ts`) and ran Pillow 13.0.0 for two claims.

Verdict: **CHANGES_REQUESTED** (0 HIGH, 6 MEDIUM, 8 NIT).

## Coverage summary

- Design Area (i) steps 1 to 5, the four Pillow mitigations, the model-copy rules, content blocks, history resend and replacement, persistence of attachments, document staging (20-file cap, unsent, deleted and expired rows, 25-candidate test), telemetry and the error table each map to a requirement (R1 to R15) and to a plan task with named tests.
- Deferred and Not chosen: nothing is built. HEIC, AVIF, BMP and TIFF are only detected so they can be refused. JSON stays out of the chat allow-list. A test pins "no audio or video type, no audio block". Native PDF input is absent. Images are never staged, so the "images as documents for text-only models" idea is not built.
- `/v1` and API keys: `public.py`, `api_keys.py` and `public_limits.py` are not edited. The new behaviour is gated by `file_features`. Task 11 plans the §5.2 extension (plain-string history, no download, no staging query, no note strings, `PublicChatRequest` has no attachment field, source greps), with mutation checks. Task 8 re-runs area b's `test_file_tools_v1_regression.py`. Task 18 plans the `git diff` name check.
- Builder-verifies: §9 items 1, 2, 7, 8, 11 and the browser pass are tasks (1, 12, 10, 12, 10, 17). Live token measurement is conditional on a key already in the shell, which is allowed.
- The decision-log departures are disclosed as build-time calls (spec §9 items 1 to 17). The narrowing of the design's "sniff mismatch → `image_type_not_supported`" row to HEIC, AVIF, BMP and TIFF is the largest. It keeps area e's pinned `type_mismatch` behaviour and is recorded in Task 18. I accept it.

## Findings

### MEDIUM

**M1. Spec R3 and plan Task 3 disagree on an unparsable worker frame (spec R3 vs Task 3 test `test_unparsable_frame_is_processing_failed`).**
Spec R3: "an unparsable frame from a worker that exited 0 raises `ImageRejected(reason)`". The plan's test and Step 3 say the opposite: any frame violation is `ImageProcessingFailed`. The two give different HTTP results (422 vs 500) and different log levels. The coder has no way to choose.
Fix: edit spec R3 to "an unparsable frame from a worker that exited 0 raises `ImageProcessingFailed` (a bug in the worker, not the user's file: 500, ERROR)". Keep the plan as written.

**M2. The spec adds `MPO` to the `Image.open(formats=...)` allow-list, which departs from the log (4d), is unnecessary, and the plan hedges on it (spec R2 step 2 vs Task 2 `test_mpo_is_accepted` and Step 4).**
The log and design fix the list at `["PNG","JPEG","WEBP","GIF"]`. I ran Pillow 13.0.0: `Image.open(mpo_bytes, formats=["PNG","JPEG","WEBP","GIF"])` succeeds and returns `MpoImageFile`, because the JPEG factory hands it over. So the extra entry widens the decoder surface for no gain. The spec states it unconditionally, while the plan says "if Pillow rejects the file with the formats list, the list includes MPO". The spec is also not listed among its 17 build-time calls.
Fix: R2 step 2 reads: "`formats=["PNG","JPEG","WEBP","GIF"]` exactly as in the log; an MPO file opens through the JPEG plugin, and a test pins that." Drop the "MPO" entry and the conditional sentence in Task 2 Step 2. Keep `test_mpo_is_accepted`, and add an assertion that the list passed to `Image.open` equals the log's list (monkeypatch spy or a source check).

**M3. A 16-bit grayscale PNG becomes a white image, and no test covers the edge case (spec §5 edge case 2 and R2 step 6 vs Task 2 test list).**
Edge case 2 promises that 16-bit PNG "encodes without an exception". I ran `Image.new("I;16", (4,4), 40000).convert("RGB").getpixel((0,0))` and got `(255, 255, 255)`: values above 255 saturate. A scientific or scanner 16-bit grayscale PNG would reach the model as a blank white picture without any error, and the acceptance criteria would still pass. No test builds a 16-bit sample, and `image_samples.py` has no helper for one.
Fix: in R2 step 6 add: "modes `I;16`, `I;16L`, `I;16B`, `I`, `F` are scaled to 8 bit before conversion (for `I;16`: `img.point(lambda v: v / 256)` then `convert('L')`, then RGB)." Add helper `gray16_png()` (a gradient with values spanning 0 to 65535) and test `test_16_bit_gray_is_scaled_not_saturated` (the model copy's centre pixel is neither 0 nor 255, and the mean is near mid-grey). Add it to the spec §6 list.

**M4. After the first transaction commits, an error leaves the files linked but the client keeps the strip, so the retry the spec promises cannot work (spec R7 and R14 vs `stream_turn` code).**
In the code, `user_row` is committed (and in this design the files are linked in the same commit) before `validate_agent`. Errors after that point are `CompositionError`, `UnsupportedOutputFormat` (both are raised before the `message` event), and any provider or tool error after it. None of them unlinks the files, and none deletes the user message (only `SandboxBusy` calls `_discard_refused_turn`). R14 says the strip "stays after an `error` event ... that arrives before [the first token]" and that "a retry reuses the ids". For these errors the retry answers `attachment_not_found`, the strip is cleared and the user sees "Attach them again" for files that are already shown in the stored message. A provider rejecting an image is the most common such case. The plan has `test_strip_kept_after_early_error` only for an error before `message`, and nothing for an error after the commit.
Fix: state the rule in R14 and add tests in Task 16. The server-side signal is the SSE `error` event's `code`. Keep the strip only for (a) a thrown error from `streamSessionChat` (the HTTP 400 answers of the router), (b) an `error` event whose code is `sandbox_busy`, and (c) an `error` event with an `AppException` code other than `attachment_not_found` (those fire before the commit). Clear the strip, without deleting the files, for any other `error` event (they follow a stored message and linked files). Alternative: have the generic, `CompositionError` and `UnsupportedOutputFormat` branches also call an unlink helper when `attachment_ids` were linked and no assistant content exists, and say so in R7. Either choice must be named in the spec. Add `test_error_after_message_event_clears_the_strip` and `test_composition_error_after_commit_clears_the_strip`.

**M5. R14 maps `sandbox_busy` to a fixed sentence, which conflicts with the existing area b test and drops the retry time (spec R14, Task 16 Step 3 vs `ThreadPane.queued.test.tsx`).**
The existing test `shows the server message for a sandbox_busy error` expects the server's text `The sandbox is busy. Try again in about 30 seconds.` The spec requires `The server is busy. Try again in a moment.` and Task 16 says "add `sandbox_busy` to its map", while also saying the queued tests "still pass unchanged". Both cannot hold, and the fixed sentence loses the `retry_after_s` the server already provides.
Fix: do not map `sandbox_busy` in `uploadProblemMessage`. For an `error` event whose `code` is `sandbox_busy`, show `event.detail` as today and keep the strip. Remove the `The server is busy...` sentence from R14, or, if the owner wants new copy, list the change to the existing test in Task 16 Step 1 explicitly.

**M6. Task 16 is not bite-sized, and two user-visible message paths are left unspecified (Task 16; spec R14, Task 14 `checkNewFile` and `uploadAllowance`).**
Task 16 holds about 19 tests and one implementation paragraph that covers the paperclip and hidden input, paste, drop, strip lifecycle, send with and without text, error mapping on two paths, the empty bubble, hints and the `PlaygroundPage` prop. That is several commits' worth of behaviour in one commit, with no signatures for the new `send` branches. Separately: (a) the message for a file of an unsupported type (`.exe`, `.heic`, `.svg`, a text-less `type`) is never specified; Task 17 only says "client message"; (b) `uploadAllowance` returns a single `reason`, so a pasted image with Image upload off but Document upload on has no defined message (Task 16 only defines the text-only-model case).
Fix: split Task 16 into 16a (attach button, file input, `accept`, allowance hint, paste, drop, upload into the strip), 16b (send with ids, strip lifecycle, `busy` guard on the button and on the Enter path, empty-text send), 16c (error mapping on both paths, `attachment_not_found`, empty bubble). Each gets its own failing-test, run, implement, run and commit steps. In R14 and Task 14 define `uploadAllowance` as `{ image: { allowed, reason }, document: { allowed, reason }, hint }`, and add exact strings: image extension while the Image switch is off: `Turn on Image upload in the agent's Files settings.`; any other unsupported type: `This file type is not supported.`; `.heic`: `Only PNG, JPEG, WebP and GIF images are accepted.`

### NIT

**N1. The new `except AppException` branch in `stream_turn` is not gated by `file_features` (spec R7).**
It also runs for `/v1` turns. I found no `AppException` raised on that path today and `public.py` reads only `detail`, so there is no observable change now. The hard constraint is "do not touch `/v1` behaviour". Fix: add "the branch is entered only when `file_features` is true; otherwise the generic path is unchanged", or add one `test_non_file_turn_keeps_the_generic_error_path` to Task 11.

**N2. Spec R4 header says "router unchanged except two arguments"; spec §3 says the upload route "passes nothing new" and `store_chat_upload` keeps its signature.** Plan Task 5 edits only `chat_files.py`. Fix: delete the phrase "except two arguments" from R4.

**N3. `transform` sets `Image.MAX_IMAGE_PIXELS` and a warnings filter in the calling process, so the in-process tests leak them (spec R2, Task 2).** After `test_pixel_cap_boundaries` (10,000 pixels) the module value stays changed for later in-process Pillow users. Fix: apply both inside `main()` (the worker process) and have `transform` save and restore them in `try/finally`, or have the tests use `monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", ...)`.

**N4. Task 10 Step 2 mislabels the package versions** ("openai 1.7.1, anthropic 1.7.6"). `requirements.txt` has `langchain-openai==1.7.1`, `langchain-anthropic==1.7.6`, `openai==3.29.0`, `anthropic==1.13.0`. Fix the labels.

**N5. A HEIC upload to an agent with Image upload off has two defensible answers (spec R4 order vs R5).** The sniff-then-`is_unsupported_image` step runs before `check_upload_allowed`, so the answer is `image_type_not_supported`. State this in R5 and add one assertion to `test_heic_is_image_type_not_supported`.

**N6. The double-send race is argued (the lock in `link_attachments`) but not tested (spec edge case 5, Task 8a).** Add `test_concurrent_sends_of_the_same_ids_store_one_turn`, run with two `stream_turn` coroutines through `asyncio.gather` on the same ids; exactly one succeeds and the other ends with `attachment_not_found`.

**N7. The send guard is only tested through the button (Task 16 `test_send_is_disabled_while_an_upload_runs`).** `send` itself returns early on `!content`. Add to 16b a test that pressing Enter in the textarea while `busy` does nothing.

**N8. Task 12 has no commit step and its measurement script runs through `RUN` with no `PYTHONPATH` note.** `limited_worker` sets `PYTHONPATH` for the child, but the parent script imports `app.services.image_processing`. Add `PYTHONPATH=.` to the command line.

## Verified assumptions

- `limited_worker.run_worker(module, payload, limits, args)`, `WorkerLimits(cpu_seconds, memory_mb, wall_seconds, max_output_bytes)`, `WorkerFailed("limit"|"crash")`, `_minimal_env` (no secrets), `worker_entry` (applies `RLIMIT_CPU`/`RLIMIT_AS`, exits 87 on `MemoryError`, negative exit codes map to `limit`). Spec R3's mapping matches.
- `file_previews.py` creates its semaphore at import (`asyncio.Semaphore(settings.PREVIEW_WORKER_CONCURRENCY)`); R3 follows the same pattern.
- `store_chat_upload` currently refuses images with `media_type_not_supported`; `check_upload_allowed` raises `media_upload_off` before `media_type_not_supported`; `max_bytes_for`, `file_status`, `link_attachments` (no caller, `with_for_update`, `message_id IS NULL`, raises `attachment_not_found`), `build_chat_upload_model_key`, `CHAT_UPLOAD_MIME_TYPES` (includes `image/gif`) all exist as described.
- HEIC, BMP and TIFF contain NUL bytes, so `content_family` returns `binary` and `sniff_family` raises `type_mismatch`. R5's "look at `is_unsupported_image` only after the sniff raised" is therefore sound. SVG sniffs as `text/plain`.
- `ChatFile.message_id` is `ForeignKey("chat_messages.id", ondelete="SET NULL")`; `_discard_refused_turn` deletes the user row; so the unlink-and-retry after `sandbox_busy` works at the database level. `SandboxBusy` can be raised before the `message` event (queue full) and after it (wait).
- `HTTPException.__str__` is `"400: code"`, so the bare-code branch in R7 is needed for the SSE error event. `public.py` reads only `event["data"]["detail"]` and `code == "sandbox_busy"`.
- `count_tokens_approximately` accepts `tokens_per_image` and counts a standard `image` block as that number whatever the base64 length (1,005 vs 5 for a 100 KB base64 block at 1,000 per image). R10's test `test_fit_uses_the_real_counter` is sound.
- Pillow 13.0.0 is the version `docker/sandbox-requirements.txt` already pins; langchain pins match the plan except for the labels in N4.
- Frontend: `AgentFiles`, `AgentCapabilities.input_modalities`, `uploadChatFile`, `deleteChatFile`, `formatBytes`, `axiosDetail`, `streamSessionChat` (five parameters today, the error event carries `code`), `ThreadPane` props `readOnly` and `capabilities` all exist. `send` returns early on empty content today, which Task 16 changes.
- The first transaction of `stream_turn` commits the user row before `validate_agent`; the staging call runs after it, in the same session, so a document linked in this turn is a staging candidate (R11).

## Unverified or wrong assumptions

- Wrong: "`MPO` must be added to `formats`" (spec R2). It opens without it (M2).
- Wrong: "`convert('RGB')` handles 16-bit PNG" (spec edge case 2). It saturates (M3).
- Wrong: "an early error keeps the strip so a retry reuses the ids" for errors after the first commit (M4).
- Wrong: "queued tests pass unchanged" together with the new `sandbox_busy` copy (M5).
- Unverified: the exact attribute names of `langchain_google_genai.chat_models._parse_chat_history` output (the plan tells the builder to read them and record the form, which is acceptable). Whether 300 MB of address space is enough for the interpreter plus Pillow on the build host (the plan gives a fallback and a record step). Whether any provider drops an image inside a `ToolMessage` (the plan records it as a measurement with an invariant, which is acceptable).
- Not checked here: Pillow behaviour on a real phone MPO or on a CMYK Adobe JPEG; the plan's samples are synthetic, and the builder-run tests cover them.
