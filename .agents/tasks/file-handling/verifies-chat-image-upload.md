# Builder-verifies: chat image upload (area i)

Start commit: see `chat-image-upload-start.txt`. Baseline: `chat-image-upload-baseline.txt`.

| Item | How | Result |
|---|---|---|
| One Alembic head, no revision added (§9 item 1) | `PYTHONPATH=. alembic heads` in the worktree | One head, `a3f7c1d9e582`, unchanged; no migration in this area |
| Compaction wiring (§9 item 2) | `grep -rn compaction backend/app` | Before this area no run-time reader of `compaction_at_tokens`; now only `media_history.compaction_threshold` and its call in `stream_turn`. Images are replaced oldest first; text compaction does not exist |
| Standard image block per provider (§9 item 7) | `test_image_block_translation.py` offline on langchain-core 1.7.7, langchain-openai 1.7.1, langchain-anthropic 1.7.6, langchain-google-genai 4.4.1 | Pass: OpenAI and Custom `image_url` data URL; Anthropic `image` + `source.type=base64`; Gemini inline-data part; PNG copy keeps `image/png` |
| Image inside a tool message per provider | Same file, `test_tool_message_images_per_provider` (invariant: a payload that drops the image needs a profile with tool images off) | Image survives for OpenAI, Anthropic and Gemini; `tool_images_enabled` is true for all three samples |
| Image token cost per provider | Live call needs a key in the shell: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY` | Not run with a real key (none set). `IMAGE_TOKENS_ESTIMATE_BY_PROVIDER` stays empty, default 85 |
| Worker limits on this host (§9 item 8) | `process_image` with `getrusage(RUSAGE_CHILDREN)` | 40 MP RGB PNG 8000x5000: wall 0.39 s, CPU 0.38 s, peak RSS about 329 MB. 8.2 MiB noise JPEG: 0.26 s. 2000x2000 RGBA PNG (5.7 MiB): 0.64 s. All inside 10 s CPU and 512 MB; defaults stay |
| Real limits kill the worker | `test_image_processing.py` | 1 s CPU spin killed as `limit`, 0.5 s wall sleeper killed and no leftover process, 12000x12000 image under 300 MB killed as `limit`, concurrency capped at 2, environment holds no secret |
| Pixel bomb, corrupt, odd formats | `test_image_worker.py` (23) | 7000x7000 grayscale PNG rejected `pixel_cap` in under 5 s; truncated JPEG `corrupt`; BMP/TIFF `format`; palette PNG with transparency, LA, CMYK, 16-bit gray (40000 becomes 156), MPO, animated WebP, 30-frame GIF all handled; EXIF orientation 6 + GPS: copy upright and metadata-free |
| Audio and video stay out (§9 item 11) | `test_no_audio_or_video_anywhere` | No `audio/` or `video/` type in `CHAT_UPLOAD_MIME_TYPES`; `image_block` builds only `image` blocks |
| `/v1` untouched (§5.2) | `test_chat_image_v1_regression.py` (6) + `test_file_tools_v1_regression.py` + `test_public_api.py`; `git diff <start> HEAD --name-only -- backend/app \| grep -Ei 'public\|api_key'` | 23 passed; prints nothing. Mutations: forcing `file_features` on the history branch and on candidate selection each failed a test; restored |
| Mutation checks | Task 2: removing `exif_transpose`, removing `thumbnail`; Task 8a: disabling the link | Each failed its tests (1, 1, 6 failures); all restored |
| Browser pass, Chromium 1243 (scratch stack: API :8011 on scratch DB `mokinjay_fh_verify`, filesystem storage in `/tmp`, Vite :5199, Playwright-core 1.63.0) | Chosen EXIF JPEG, pasted screenshot, dropped PNG, 15 MB PNG, `.heic`, text renamed `.png`, send, early error | Pass: chosen, pasted and dropped files show `blob:` thumbnails that decode; 15 MB PNG gets "This image is larger than 10 MB." and `.heic` the unsupported-type sentence (nothing uploaded); `notes.png` (text) is accepted as a text document, as designed; send shows the thread thumbnails after refetch (3, `blob:`, naturalWidth 80/40/50) and an error line because the scratch model has no usable key (`InvalidToken`, existing wording), strip emptied because the error followed the stored message; with Image upload switched off, a second send shows "Image upload is turned off in this agent's Files settings." and keeps the strip; zero `securitypolicyviolation` events; IndexedDB and Cache API empty |
| Browser pass, Firefox 1572 (cached build via executablePath) | Same script | Chosen, dropped, 15 MB, `.heic`, send, early error: pass; no CSP violation; no client cache. Paste not drivable: Firefox's `ClipboardEvent` constructor ignores `clipboardData` (harness limit, not an app fault); paste is covered in Chromium and by `test_uploads_a_pasted_image_and_leaves_plain_text_paste_alone`. The "text renamed .png" and thumbnail-count checks that failed there follow from that (the text file is a document, only 2 images were sent) |
| Scratch teardown | Servers stopped, `dropdb mokinjay_fh_verify`, `/tmp/ciu-*` removed; ports 8001 and 5173 were not used (and were free) | Done |

## Gates (final commit)

- Backend `pytest unit_tests/ -q -m "not docker"`: 2468 passed, 21 skipped, 0 failed, 92 deselected (baseline 2307 / 21 / 0). No standing failures in `test_builtin_tools.py` appeared in this run. No docker-marked test applies to this area.
- Area tests: `test_image_settings` 3, `test_image_worker` 23, `test_image_processing` 13, `test_file_sniff_images` (with `test_file_sniff`) 52, `test_chat_upload_images` + legacy upload tests 108, `test_chat_send_attachments` 15, `test_media_history` 19, `test_stream_turn_link` 11, `test_stream_turn_images` 7, `test_stream_turn_history` 8, `test_stage_chat_files` 12, `test_image_block_translation` 9, `test_chat_image_v1_regression` 6.
- Frontend `npm test`: 42 files, 400 tests passed (baseline 331). `npm run build`: ok. `npm run lint`: 40 problems (39 errors, 1 warning), equal to the baseline; none in files this area added.
- `alembic heads`: one head, unchanged. `git status` shows no `docs/` path. One logical change per commit (see `git log --oneline <start>..HEAD`).
- Commands: `fish -c "source '<main>/.agents/tasks/file-handling/test-env.fish'; cd '<WT>/backend'; ./venv/bin/python -m pytest unit_tests/ -q -m 'not docker'"`; `cd <WT>/frontend && OPENUI_TELEMETRY_DISABLED=1 npm test && npm run lint && npm run build`.

## Carried review findings

M1 to M6 and N1 to N8 of the docs loop were applied; where each lives is listed under "Build-time calls (chat image upload, area i)" in the decision log (items 2 to 12). N2 and N4 are wording fixes to the spec and plan (not edited; the decision log supersedes them).
