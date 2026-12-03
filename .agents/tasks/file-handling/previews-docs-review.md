# Review: area (f) previews, spec and plan

Reviewed: `docs/superpowers/specs/2026-11-26-file-handling-previews-spec.md` and `docs/superpowers/plans/2026-11-26-file-handling-previews.md`, against the design (Area (f), §5, §9, §10.3), the decision log, the owner's brief and the worktree code (`.worktrees/file-handling`, head `5b23af4`).

**Verdict: CHANGES_REQUESTED** (4 MEDIUM, 0 HIGH, 8 NIT).

## Coverage check

- Every Area (f) requirement has a requirement and acceptance criteria: dialog per kind, blob URLs revoked, PDF iframe without `sandbox` and only for `application/pdf`, text cap, Markdown through the unchanged renderer, JSON pretty-print, CSV/XLSX table with tabs, truncated label and `note`, download-only for DOCX/PPTX/SVG/HTML, chips, thumbnails, Save to library, expiry, 410 state, no client cache, CSP, drift/mirror, builder-verifies (Picker origins, PDF under the final CSP).
- No decision reopened. Nothing from Deferred or Not chosen is built: no DOCX/PPTX/SVG/HTML preview, no audio/video, no JSON as a chat upload type. Gallery, zoom, folder picker, Range requests and client cache are listed as out of scope.
- `/v1` and API keys: `public.py`, `api_keys.py`, `public_limits.py`, the chat-files router and the sweeper are not edited. Task 2 and Task 11 check this. The only backend change is `schemas/playground.py` and `routers/playground.py`, which `/v1` does not use.
- `attachment_ids` and the composer are left to area i, which matches `build-order.md` (gap 7 and "Rules carried").
- Builder-verifies items 9 (Picker origins; PDF in iframe under the final CSP in Chromium and Firefox) are tasks (9 and 10) with a recorded output file.

## Findings

### 1. MEDIUM: the drift test only checks one direction, so R10's acceptance criterion cannot hold

Where: spec R10 and plan Task 4 (`test_image_text_table_pdf_sets_match_the_server`).
The test iterates "the union of the four frontend sets plus a probe list" and compares `preview_kind_for(mime)` with the frontend kind. If the server gains a preview type (for example `image/bmp` added to `_IMAGE_TYPES`), the frontend union does not contain it and the probe list does not either, so the test passes. The criterion says "changing a constant on either side fails the test". The mutation check in Task 4 only edits the frontend side.
Fix: also iterate the server's own sets. In the test, import `app.services.chat_files` and walk `_IMAGE_TYPES`, `_TEXT_PREVIEW_TYPES`, `{"text/csv", XLSX}` and `"application/pdf"`; assert each is in the frontend set of the same kind. Equivalently, assert set equality per kind: `{m for m in frontend_all if preview_kind_for(m) == "image"} == set(IMAGE_PREVIEW_TYPES)` and the reverse over the server constants. Add a second mutation check (add `image/bmp` to `_IMAGE_TYPES` temporarily, expect failure, restore) to the Task 4 record.

### 2. MEDIUM: the Google Picker origins cannot be tested, and the plan gives no rule for what happens then

Where: spec R9, R12, Build-time call 3; plan Task 9 Step 4.
The design says the builder "tests the Picker flow before keeping the change" and lists "Picker origins" under Builder verifies. The spec accepts that no live test is possible (no owner client id or API key) and keeps the change with "flagged for the owner". Two gaps:
- The origin list (`docs.google.com`, `content.googleapis.com`, `accounts.google.com`) is said to come from "the Picker's documented frames" with no source named. `lib/googlePicker.ts` also loads `apis.google.com/js/api.js`, whose gapi iframes are a known additional frame host; the plan does not say it was checked and excluded.
- The brief's rule for a builder-verifies item that cannot be met is to record it and send an info message to the parent. Task 10 does this for the Playwright fallback only; Task 9 only "flags for the owner" in a file nobody is told to read. Because `frame-src` blocks everything not listed, a missing origin silently breaks the existing Drive import.
Fix: in Task 9 Step 4, (a) cite the documentation page the three hosts were taken from and state whether `apis.google.com` is intentionally excluded, with the reason; (b) add the step "send an info message to the parent: Picker not exercised live, `frame-src` lists three hosts, console shows the blocked host if a Picker frame fails"; (c) put the same sentence into the area's final report text in Task 11 Step 2.

### 3. MEDIUM: Task 10 Step 2 cannot be run as written (an agent cannot be created without a model)

Where: plan Task 10 Step 2 ("create an agent without a model").
`AgentCreate.llm_profile_id` is `Field(min_length=1)` (`schemas/agent.py` l.29), so `POST /agents` answers 422. The Playground page also reads agent capabilities from the model, so an agent with no model may not load a session. The builder has to improvise the seed, and the task is meant to be exact.
Fix: replace the clause with: "insert an `LlmProvider` connection and an `LlmProfile` (placeholder encrypted key, never called) through the scratch DB session in the same seed script, create the agent through `POST /agents` with that profile id, then create the session". Nothing in the browser pass sends a chat message, so no key is used.

### 4. MEDIUM: Tasks 6 and 7 are not bite-sized, and their implement steps carry no signatures

Where: plan Task 6 (about 25 tests, four viewers, save flow, error states, one Step 3, one commit) and Task 7 (chips, thumbnails, dialog wiring, 12 tests, one commit).
The brief requires bite-sized TDD tasks with exact files, signatures, tests and commit steps. Task 6 is the largest unit in the area and the one the Review Focus leans on most (hostile content, iframe gate, abort and revoke). One red-green-commit cycle covering all of it hides which test drove which code, and Step 3 is a paragraph of prose with no component signatures or state shapes.
Fix: split Task 6 into 6a shell, header, footer and states (`gone`, `busy`, `unreadable`, `failed`, Download, Save and its toasts, `previewable: null` body), 6b image and PDF views (`ImageView`, `PdfView`), 6c text, Markdown and JSON (`TextView`), 6d table (`TableView`). Each sub-task gets its own failing tests, run command and commit. Give the inner component signatures in the plan, for example `function PdfView({workspaceId, file}: {workspaceId: string; file: ChatFile}): JSX.Element` and `type ViewState = 'loading' | 'ready' | ChatFileProblem`. Split Task 7 into 7a chips (no thumbnails) and 7b `Thumbnail` with the lazy hook.

### 5. NIT: wrong expected test count in Task 2

Step 4 says "Expected: 8 passed". The step and spec §7 list nine tests (`test_public_router_untouched_by_previews` is the ninth). Change to 9.

### 6. NIT: `expiryLabel` test depends on the machine's time zone

Task 4 asserts the label of `2026-12-24T10:00:00Z` contains `24`. In UTC-11 that instant is 23 Dec. Use `2026-12-24T12:00:00Z` (any zone from UTC-12 to UTC+11 shows 24) or pin `TZ=UTC` in the test setup.

### 7. NIT: place the `files_delivered` early return after the hook

Task 8 says "early `return null`". `ActivityCard` calls `useState` first (l.97) and the existing `unavailable` return sits after it. State that the new return goes next to the `unavailable` line, after the hook, so the rules of hooks hold.

### 8. NIT: iframe height and Modal title are not specified

Spec R5: an `<iframe>` has a 150 px default height, and `Modal` takes `title: string` only. Add: iframe `className="h-[70vh] w-full"`; `title={file.filename}`, `description={`${formatBytes(file.size)} · ${expiryLabel(file)}`}` for the header line.

### 9. NIT: R4 and §3.2 disagree on the hook's return value

R4 lists `{url, contentType, state, error}`; §3.2 adds `ref`. Name `ref` in R4 as well.

### 10. NIT: R2 says `attachments: ChatFile[]`, scope and plan say optional

Spec R2 prose: "adds `attachments: ChatFile[]`"; §1 item 2 and Task 3: optional. Make R2 say `attachments?: ChatFile[]`.

### 11. NIT: key the viewers by file id

Task 6 says each viewer "unmounts with the file". State `key={file.id}` on the view component inside the dialog, so a changed `file` prop cannot show the previous file's text or table.

### 12. NIT: `_to_message_response` default is a tuple, the schema field is a list

Spec §3.1 `attachments: Sequence[ChatFileResponse] = ()`. Say `list(attachments)` is passed to the model.

## Verified Assumptions

- `services.chat_files.to_response(row, now)`, `preview_kind_for`, `file_status` exist with the stated behaviour; `_IMAGE_TYPES` includes GIF; `ALLOWED_UPLOAD_MIME_TYPES` is the 11-type library set (no GIF), matching `canSaveToLibrary`.
- `ChatFile.message_id` and `session_id` are `SET NULL` foreign keys; index `ix_chat_files_session_created` supports the one query.
- `get_session` exists at `routers/playground.py` l.340 and builds messages through `_to_message_response` (l.238); no other route returns messages.
- `_deliver_run_files` emits `files_delivered` `{id, filename, mime_type, size, category, expires_at}` and `files_not_delivered` `[{name, reason}]`; `_deliver_once` passes each event to `_remember`, so they are also stored in the assistant message's `activity` (the file-tools spec claim holds). They are yielded as SSE `activity` events.
- `public.py` contains neither `attachments` nor `ChatFile`, so `test_public_router_untouched_by_previews` will pass.
- `frontend/index.html` l.11 has only `img-src 'self' data: blob:`; adding `frame-src` is a new restriction, as the plan treats it. `lib/googlePicker.ts` loads `apis.google.com/js/api.js` and `accounts.google.com/gsi/client` as scripts; there is no `script-src`.
- `ThreadPane` already takes `workspaceId`; `PersistedTurn` is memoised on the message; `ActivityCard` has the `UnavailableCard` pattern to copy; `ThreadPane.queued.test.tsx` exists as the setup model; `Tabs`, `Modal` (`lg` max, no `xl`), `toast` with `getToasts`/`clearToasts`, `axiosDetail` and `FileItem` exist.
- Vitest includes `src/**/*.test.{ts,tsx}`; jsdom provides `Blob.prototype.text` and has no `IntersectionObserver` (tested in the worktree), so the "no observer loads at once" path is the jsdom default.
- Backend fixtures `engine`, `db_session`, `client`, `auth_headers`, `test_workspace` exist in `conftest.py`; `ChatMessage.seq` comes from a sequence.
- Cached Playwright browsers `chromium-1243` and `firefox-1572` exist under `~/.cache/ms-playwright`; the frontend lint baseline on main is 40 problems.

## Unverified / Wrong Assumptions

- Wrong: an agent can be created through the API without a model (finding 3).
- Unverified: the three Picker frame hosts are complete (finding 2). No source is cited and no live run is possible.
- Unverified: the Playwright version matching revisions `chromium-1243` and `firefox-1572` resolves offline. The plan has a recorded fallback, which is acceptable.
- Wrong as an acceptance claim: "changing a constant on either side fails the drift test" (finding 1).
