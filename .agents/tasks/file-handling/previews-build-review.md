# Chat file previews, chips and attachments on messages (area f)

Adds `attachments` to session messages (one extra query per session read), an authenticated blob-URL hook, a preview dialog with image, PDF, text/Markdown/JSON and table viewers, chips and lazy thumbnails on messages, a `files_not_delivered` warning card, and a CSP `frame-src` for blob and Google Picker frames. The diff matches the spec's file list. The only backend files touched are `routers/playground.py` and `schemas/playground.py`. `/v1`, API keys, the chat-files router, the sweeper, storage and migrations are untouched. Content from files and models reaches the DOM only as React text nodes, or through the unchanged Markdown renderer.

Watch for: (1) the download helper revokes its object URL synchronously after `click()` (possible, low impact); (2) a sheet with headers but zero rows shows "no values" and hides the header row (confirmed, cosmetic); (3) the Google Picker `frame-src` origins are not exercised live (recorded and flagged to the owner).

**Verdict**: APPROVED

## High-level view

The backend change is small. Linked chat files are fetched with one query for the whole session and grouped by message. Expired and deleted rows are kept so a chip can say "no longer available", and unlinked uploads are excluded. A query-count test pins that the count does not grow with the number of messages.

The frontend fetches every file through the authenticated Axios client and shows it from an object URL or from parsed JSON. `useBlobUrl` aborts on unmount and revokes on unmount and on dependency change. The type lists in `filePreview.ts` are mirrored from the server, and a drift test checks them in both directions. The coder mutation-checked it from each side.

The PDF iframe has no `sandbox` attribute, which is required for the browser PDF viewer. It is rendered only when the response media type is exactly `application/pdf`. The media type is parsed from the header and parameters are dropped. The coder verified this in a real Chromium and Firefox pass against a scratch stack. Hostile Markdown, CSV cells and text rendered as text, and no CSP violation or client-side cache entry appeared.

Preview dialog state is keyed by file id. Failed loads are reported up through `onProblem`, so a `gone` result hides Download and Save. Viewers are split into one file each, as the plan carried over from review findings.

<details>
<summary>Issues (3)</summary>

1. **Download revokes immediately** (possible) — `downloadChatFile` calls `URL.revokeObjectURL` right after `link.click()`. Some browsers can cancel the save. Defer the revoke with a `setTimeout`. Not blocking; Chromium and Firefox were driven in the browser pass, but the download path was not named there.
2. **Header-only sheet hidden** (confirmed, cosmetic) — `TableViewer` shows "This sheet has no values." when `rows` is empty even if `columns` is non-empty. This matches the spec's wording for an empty sheet. Consider showing the headers.
3. **Picker frame origins unverified** (possible) — the three `frame-src` hosts come from documentation, not a live Picker. The owner action is already recorded in the decision log.

</details>

<details>
<summary>Details</summary>

### Attachments query and response shape

`_attachments_by_message` filters on workspace, session and `message_id IS NOT NULL`, and orders by `created_at, filename, id`. The tie-break is deliberate because files from one turn share a transaction timestamp. The model field defaults to `[]`, so old clients and rows are unaffected. The nine backend tests cover ownership by message, status values, cross-session and cross-workspace exclusion, the query count and a guard that `public.py` is not edited.

### Viewer isolation and the unsandboxed PDF frame

The unsandboxed frame is the one risky surface. The guard is on the response's declared type, and the server serves preview bytes with the stored type. The server already restricts the preview allow-list, answers 415 for other types before reading the object, and serves text under `Content-Security-Policy: sandbox`. The client check is therefore a second layer. `frame-src` does not allow arbitrary origins, and Markdown cannot create frames because raw HTML is not rendered.

### CSP change

`img-src` is unchanged. `frame-src` is added with no wildcard, and a unit test pins the exact string. Restricting frames could break an existing frame that was not on the list. The spec reviewed Picker and OneDrive (OneDrive navigates the page) and flagged the Picker for the owner.

### Process and hygiene

Commits are one logical change each, with test results recorded in the messages. No files were deleted. The steering edits contain no dates, hashes or secrets. The recorded gates were backend 2229 passed, 0 failed, and frontend 331 tests passed with build ok and lint equal to the baseline of 40 problems. These were read from the commit messages and `verifies-previews.md`, not re-run.

</details>

<details>
<summary>File map</summary>

- `backend/app/routers/playground.py`, `backend/app/schemas/playground.py`: attachments query and field.
- `backend/unit_tests/test_playground_attachments.py`, `test_preview_type_parity.py`: new tests.
- `frontend/src/api/chatFiles.ts`, `api/playground.ts`: API module and types.
- `frontend/src/lib/filePreview.ts`: type mirrors and helpers.
- `frontend/src/hooks/useBlobUrl.ts`: blob URL hook.
- `frontend/src/components/playground/{FilePreviewDialog,AttachmentChips,ThreadPane,ActivityCard}.tsx` and `preview/*`: UI.
- `frontend/src/components/ui/Modal.tsx`: `xl` width.
- `frontend/index.html`: CSP.
- `.kiro/steering/*`: state docs.
- Tests and test utilities for each of the above.

Full diff: `git diff 5b23af4..HEAD` in `.worktrees/file-handling`.

</details>
