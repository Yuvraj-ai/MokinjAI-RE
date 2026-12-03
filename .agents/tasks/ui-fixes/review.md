# UI fixes: composer, chips, Modal focus, Playground send/scroll/shimmer

Frontend-only change (9 commits on `ui-fixes`, 32 files under `frontend/src`; no backend, `.env`, `docs/` or secret files touched). It implements audit group A, a focus-managing shared Modal, and the three Playground fixes D1 (sent message disappears), D2 (scroll snaps back while streaming) and D3 (Thinking shimmer). Nothing from C was built, and no push or merge is visible in the history.

Watch for: a few audit sub-items were consciously skipped (listed in the issues), and `pendingUser` is cleared only after `onTurnEnded` resolves, so a failed refetch could leave the message shown from the local copy (possible, not traced).

**Verdict**: APPROVED

## High-level view

The not-delivered reasons now cover the full closed set in `fileops/reasons.py` (nine kernel codes plus four host codes, plus `too_large`) as sentences, and an unknown code reads as a generic sentence instead of leaking the code. The composer strip keeps the file name on every item, marks failures with an icon, a red border and `role=alert` text, caps height with scroll, dims an uploading image under a spinner, and moves the hint line into a persistent `aria-live=polite` region. Chips become a labelled list with per-file action names, type icons and a muted "No preview" note.

Modal gains focus-in, a Tab/Shift+Tab wrap, Escape (already there) and focus return. The opener is captured during render so an `autoFocus` child cannot hide it, and a child that already holds focus keeps it.

D1 root cause: ThreadPane rendered only the stored `messages` prop, which is refetched after the stream ends. The fix is a local `pendingUser` rendered through the shared `UserTurn`. D2 root cause: an effect on `[messages, inflight]` called `scrollIntoView` on every streamed update. The fix is `useStickToBottom`, which judges position from scroll events with a 48px threshold. D3 is `TextShimmer` with the owner's mask pattern, theme tokens, reduced-motion fallback and `role=status`.

<details>
<summary>Issues (6)</summary>

1. **Skipped audit sub-items (likely, non-blocking)** — PDF filename fallback and table truncation counts need backend data; fixed dialog height, toast/dialog overlap, not-delivered notice placement, shared callout styles, the dark Switch off-track contrast and the "where did it save" toast text were not done. Report these to the owner as open items rather than treating audit 5 to 9 as fully closed.
2. **pendingUser cleared after refetch (possible, non-blocking)** — if `onTurnEnded` rejects, check that no stale or duplicated message remains. Not traced.
3. **Failed send still clears typed text (confirmed, pre-existing)** — left to keep D1 shallow. Acceptable.
4. **role=status inside the Thinking toggle button (possible)** — the ThinkingCard header button contains a nested live region; a screen reader may announce it on every mount. Check with a screen reader.
5. **Sandbox queue line stays plain text (confirmed)** — deliberate because it carries a queue position, but the brief says "wherever Playground shows waiting/thinking". Confirm with the owner.
6. **Lint and suites not re-run (by instruction)** — the 40-problem lint baseline and 471 passing tests rest on the coder's recorded results.

</details>

<details>
<summary>Details</summary>

### Scope and coverage

Every group A item has code and a test: reasons (`filePreview.test.ts`, 17 failed before), composer (`ComposerAttachments.test.tsx`, `ThreadPane.composer.test.tsx`), chips (`AttachmentChips.test.tsx`), mobile switches and model rows (`AgentFileSwitches.test.tsx`, `ModelRow.test.tsx`). The reworded "This model cannot read images. You can still attach documents." is a composer hint, not the agent-dialog note C excludes. The Playground three-pane layout and sidebar drawer are untouched; the 390px Playground screenshots show that out-of-scope layout.

### D1, D2, D3 proof

`ThreadPane.sending.test.tsx` was written first (3 failed before the fix), and the browser log shows the user message count in the thread going from 0 to 1 during streaming. D2 is covered by `useStickToBottom.test.tsx` plus a real wheel check: before, the view jumped 486 to 1127; after, it held at 207 while content grew, and it follows again at the bottom. The shimmer matches the brief (base layer, overlaid motion layer, `linear-gradient` WebkitMaskImage, 200% 100% size, 100% 0% to -100% 0%, 1.5s, infinite, linear, `text-ink-muted` and `text-ink` tokens, `useReducedMotion` static, `role=status` with `aria-label`). It replaces the waiting dots and the live ThinkingCard label.

### Screenshots

I opened the after screenshots for composer errors, history with chips and the not-delivered card, Thinking in dark, the 390 agent Files dialog and the 390 Models unconfirmed note. The Files switches keep their shape, the model row stacks, the unconfirmed note is small, readable and colourless, errored composer items show name, icon, border and sentence, and chips show unique actions with a muted "No preview". This was a sample across browsers and themes, not all 138 per side.

</details>

## File map

<details>
<summary>Files</summary>

Modal.tsx (focus management); TextShimmer.tsx and useStickToBottom.ts (new); ThreadPane.tsx (pendingUser, stick-to-bottom, drag highlight, hint line); ComposerAttachments.tsx, AttachmentChips.tsx, FilePreviewDialog.tsx, TableViewer.tsx, ProblemNotice.tsx, ActivityCard.tsx, ThinkingCard.tsx (Playground components); ModelRow.tsx, AgentFileSwitches.tsx, Controls.tsx (mobile); filePreview.ts, chatUploads.ts (copy and labels); matching tests. Full diff: `git diff 6cfc66b...HEAD`.

</details>
