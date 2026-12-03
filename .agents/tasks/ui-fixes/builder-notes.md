# Builder notes: ui-fixes (iteration 1)

Branch `ui-fixes` in `.worktrees/ui-fixes`, base 6cfc66b. Frontend only; no backend file changed.

## Commits (oldest first)
1. 8225ab2 Modal: focus moves in (stays on an autofocused control), Tab/Shift+Tab wrap, focus returns to the opener on close/unmount, aria-describedby, focus ring on Close. Opener is noted through state during render (a ref read failed the lint baseline).
2. 5c3a7d3 Not-delivered reasons: sentence for every kernel/host reason plus `too_large`; unknown code reads "The file could not be delivered."; card is role=status.
3. 6fed6c0 Composer: errored items keep name, alert icon + red border, role=alert; strip max-h-40 scroll; image size and dim+spinner while uploading; focus rings, 36px attach / 32px remove, 16px paperclip; aria-live=polite hint line; drag-over highlight; shortened unsupported sentence; "This model cannot read images. You can still attach documents."; no-session attach title.
4. b496220 Chips: `<ul aria-label="Attachments">`, actions named "Preview/Download <file>", "Save to library: <file>"; type icons; "No preview" note; expired title; Save disables then shows "In library"; thumbnail placeholder; expiry reads "in less than a day / N days" within 3 days.
5. 56c106d Preview dialog: "Saved to library" disabled state, gone-state copy, table scroll region focusable and named, numeric columns right-aligned mono.
6. 27cfdf9 Mobile: Switch shrink-0, switch hints 11px muted, model row header wraps (status/buttons first line, inputs full width), unconfirmed note 11px ink-muted sentence case (still colourless).
7. df29ebc D1. 8. 3d595da D2. 9. 2fc6806 D3 + lint cleanup.

## Root causes
- D1: ThreadPane rendered only the stored `messages` prop; PlaygroundPage refetches it in `onTurnEnded`, after the whole stream. Only the assistant draft had an in-flight copy. Fix: `pendingUser` (text + attached files) rendered through the shared `UserTurn`, cleared with the in-flight copy and on session switch.
- D2: an effect on `[messages, inflight]` called `scrollIntoView` on every update (~20/s while streaming). Fix: `useStickToBottom` judges position from scroll events only (48px threshold); follows only at the bottom; sending or opening a session resumes.
- D3: `TextShimmer` (framer-motion 14.14.0, owner's mask pattern, theme tokens, reduced-motion static, role=status). Used for the waiting bubble and the live thinking card. The sandbox queue line stays plain text (it carries a position).

## Verification
- `npm test`: 471 passed. `npm run build`: ok. `tsc -b`: clean. `npm run lint`: 40 problems = baseline (none in touched files).
- Tests written first for D1 (3 failed before fix), reason labels (17 failed before), composer and Modal. Chips/preview/mobile tests were written together with the code.
- Browser evidence (scratch DB, backend 8011, stub model 9911, Vite 5175; all torn down, scratch DB dropped):
  - `.playwright-mcp/ui-fixes/before/` (base 6cfc66b) and `.../after/`: 138 PNGs each, Chromium and Firefox, light/dark, 1440/390. Names `<surface>__<browser>-<theme>-<width>.png`.
  - `behaviour-log-<browser>.json`: before, user message count in thread 0 during streaming; after 1. Focus after opening the preview: before on the opener (outside dialog), after inside; after close returns to the Preview button.
  - `scroll-check.json` (real wheel scroll while streaming, both browsers): before the view jumps back to the bottom (e.g. 486 -> 1127); after it holds (207 -> 207 while content grew 599 -> 1240) and returns to following at the bottom (gap 0).
  - Caveat: the `scroll-up-held` entries in `behaviour-log-*` came from a script that scrolled before the thread overflowed at 1440; use `scroll-check.json` instead. The 390 Playground is the out-of-scope broken three-pane layout, so some 390 resume values there are not meaningful.

## Not done (and why)
- Out of scope per owner: Playground three-pane mobile layout, mobile sidebar labels, agent-dialog model/image note.
- Audit items skipped: PDF filename/own fallback (needs backend header), table truncation counts (server totals), fixed dialog height, toast/dialog overlap, notice placement (not-delivered above reply), shared callout styles, dark off-track contrast of the shared Switch, "where did it save" toast text.
- A refused/failed send still clears the typed text (pre-existing); not changed to keep D1 shallow.
- Firefox needed `executablePath` to the installed firefox-1572 for screenshots only.
