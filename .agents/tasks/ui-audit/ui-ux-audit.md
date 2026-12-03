# UI/UX audit: file handling, image input, Workflows deprecation

Main at 6cfc66b. Audit only: no product code changed, nothing committed.

## Method and coverage

- Scratch stack: local DB `mokinjay_uiaudit`, backend on 8011 (subprocess sandbox, local storage), Vite on 5175, an OpenAI-compatible streaming stub on 9911. Ports 8001/5173, `.env` and Neon were not touched.
- Playwright 1.65 driving Chromium and Firefox, light and dark (`mokinjay-theme`), widths 1440 and 390. About 350 screenshots are in `.playwright-mcp/ui-audit/`. File names are `<surface>__<browser>-<theme>-<width>.png`, for example `pg-thread-sent__chromium-light-1440.png`. Below, `<tag>` means "every browser/theme/width variant"; the named variant is the clearest one.
- Seed data: a custom connection with `stub-vision` (Image ticked) and `stub-text`; a second connection relabelled `openai` with provenance rows (`source: openrouter`, `source: langchain`, unconfirmed); three agents (Vision: all three switches on; Text: image and document upload on but a text-only model; Plain: all off); a session with image, PDF, CSV, XLSX, DOCX, TXT and MD attachments; generated files (XLSX, PDF, long-named DOCX, an expired CSV); an activity row with `files_delivered` and five `files_not_delivered` reasons; a legacy workflow row.
- Not reachable here: a real generated-file delivery from the sandbox (rows and activity were inserted into the DB instead), a real hosted provider test (provenance was set by SQL), real image understanding by a model.
- Harness artefact, not a product bug: I gave the seeded expired file the same storage key as `data.csv`. The sweeper purged it, so the later `data.csv` previews at 390 and in some Firefox runs show "This file is no longer available." That does show the gone state, but ignore it as a CSV finding.
- Firefox headless has no built-in PDF viewer. `preview-report.pdf__firefox-*` shows a browser fallback. Treat it as an environment limit, with the caveat in section 7.

Severity: blocker = feature unusable; major = clear defect or accessibility failure in a common path; minor = noticeable; polish = refinement.

---

## 1. Sidebar: Workflows "Deprecated" badge

Screens: `sidebar-expanded__chromium-light-1440.png`, `sidebar-collapsed__chromium-light-1440.png`, `sidebar-expanded__chromium-light-390.png`, `sidebar-collapsed__<tag>`.

Good: the expanded sidebar (hover) shows a warning-tone small badge aligned right. It matches the Badge primitive and is legible in light and dark.

- **Major. Mobile drawer has no labels, so the badge never shows.** At 390 the hamburger opens a narrow icon rail with an X (`sidebar-expanded__chromium-light-390.png`). Labels and the Deprecated badge are not rendered because `isExpanded` is false. Touch users cannot tell what any icon is, let alone that Workflows is deprecated. Fix: in `components/layout/Sidebar.tsx`, treat the mobile overlay as expanded (render labels and the badge when the drawer is open).
- **Minor. The collapsed rail gives no marker.** `sidebar-collapsed__chromium-light-1440.png`: the Workflows icon looks like every other item. The only hint is a `title` tooltip, which does not exist on touch and is not exposed as a visible state. Fix: in `Sidebar.tsx` dim the icon (`opacity-60`) for `item.deprecated`, or add a 6px warning dot; add `aria-label="Workflows, deprecated"` on the collapsed link (currently only `title`).
- **Polish. Active-item pill plus badge.** On the Workflows route the active pill and the warning badge sit together (`sidebar-expanded` while on `/workflows`); the badge border colour fights the muted pill. Acceptable; no change needed unless the owner wants it quieter.

## 2. Workflows pages: deprecation banner

Screens: `workflows-list__<tag>`, `workflows-list-with-card__chromium-dark-390.png`, `workflow-edit-banner__chromium-light-1440.png`, `workflow-edit-banner__chromium-dark-1440.png`.

Good: the banner is a warning callout with an icon, a clear title and one actionable sentence ("Build an agent instead…"). Contrast is fine in both themes.

- **Minor. Banner is full-bleed with 12px side margin on the editor page but sits inside the 960px column on the list page.** Same message, two shapes (`workflow-edit-banner__chromium-light-1440.png` vs `workflows-list__chromium-light-1440.png`). Fix: use one `WorkflowDeprecatedBanner` layout wrapper in `components/dashboard/WorkflowDeprecatedBanner.tsx`.
- **Minor. The editor still presents live affordances.** The black primary Save, the draggable module palette and a New Workflow button are all enabled while the banner says "non-functional". Only Run and New Workflow look greyed. Users will edit a canvas that cannot run. Fix: disable or hide Save and the palette in `pages/WorkflowEditor.tsx`, or state "You can still view and edit, but it cannot run" in the banner.
- **Minor. The greyed New Workflow button has no explanation.** `workflows-list-with-card__chromium-dark-390.png`: the disabled button looks like a loading state. Fix: add `title` and `aria-describedby` pointing at the banner text in `pages/Dashboard.tsx`.
- **Polish. Mobile header wrap.** At 390 the Deprecated badge falls onto its own line under the title (`workflows-list-with-card__chromium-dark-390.png`). Put it inline with `flex-wrap items-center gap-2`.
- **Polish. The empty state still says "Create your first workflow to get started."** (`workflows-list__chromium-light-1440.png`) next to a banner saying you cannot create workflows. Replace with "No workflows." and remove the call to action.

## 3. Models page: Image input, provenance, unconfirmed, custom rows

Screens: `models-page__<tag>`, `models-edit-collapsed-0/1__<tag>`, `models-edit-expanded-0__chromium-light-1440.png` (custom), `models-edit-expanded-1__chromium-light-1440.png` (hosted), `…-dark-1440`, `models-edit-expanded-1__chromium-light-390.png`.

Good: "Inputs" fieldset with Text (checked, disabled) and Image input; provenance is `source: <name>` in very small light text with no colour or icon, as the owner asked. Custom rows show no provenance. The dialog primary button is "Test connection", which fits the test-as-save convention.

- **Minor. The unconfirmed message is long and sits under the checkbox in the same small grey.** The text (`inputs not confirmed, treated as text only until you tick Image input or sync`) is correct, but at 10.5px light grey (`ModelRow.tsx` `SOURCE_LINE` style) it reads as provenance, not as a warning that changes behaviour. I could only confirm it exists in code and by the layout of `models-edit-expanded-1`; the unknown row sits below the fold of the dialog in every capture. Fix: keep the colourless rule but use `text-ink-muted` (not `ink-subtle`) for this one line so it passes 4.5:1, and drop the lower-case start ("Not confirmed: treated as text only until you tick Image input or sync.").
- **Minor. The card list shows chips only (`stub-text available`).** No icon or text says which model accepts images, so users must open Edit to learn it. Fix: in the provider card (`pages/ModelsPage.tsx`), append a small "image" word to the chip text for image-capable models. Plain text, no colour.
- **Minor. Contrast of the 10.5px helper lines.** `text-ink-subtle` at 10.5px is the lightest token at the smallest size. Measured visually in `models-edit-expanded-1__chromium-light-1440.png`; I did not compute ratios. The design notes ask for muted text at 4.5:1 or better. Fix: raise `SOURCE_LINE` to 11px and `text-ink-muted`.
- **Major (mobile). Row header inputs collapse at 390.** `models-edit-expanded-1__chromium-light-390.png`: Model ID and Display name inputs are about 55px wide and truncate to "stub-"; the status badge and chevron take the rest. Fix: in `ModelRow.tsx` stack the header into two lines below `sm`, with the Available badge and the chevron on the first line.
- **Polish. Expand chevron keeps a grey "pressed" tile after a click.** Visible on the second row in every `models-edit-expanded-*` shot. It is the focus style; use `focus-visible` only.
- **Polish. The dialog title bar and the first fields scroll under a sticky header with no divider.** In `models-edit-expanded-0__chromium-light-1440.png` the "Stored — leave blank to keep" field is clipped by the heading. Add a bottom border or shadow to the sticky header in `ui/Modal.tsx`.

## 4. Agent configuration dialog: Files section

Screens: `agent-dialog-files-Vision__chromium-light-1440.png`, `…-Text__…`, `…-Plain__…`, `…__chromium-dark-1440.png`, `agent-dialog-files-Vision__chromium-light-390.png`.

Good: one card, three switches with a label and a one-line help text, and "Files are kept for 30 days" on Document output. Switch labels are exposed to assistive tech through `Switch label=`.

- **Major (mobile). Switches are squashed into half-moons.** `agent-dialog-files-Vision__chromium-light-390.png`: the Document upload and Document output switches lose width because the help text wraps and the switch is a shrinkable flex child. Only the first stays round. Fix: add `shrink-0` to the `Switch` wrapper in `components/agents/AgentFileSwitches.tsx` (and to the `Switch` primitive root in `ui/Controls.tsx`).
- **Major. No state depends on the model, so the "disabled/greyed" cases do not exist here.** The Text agent has Image upload on with a text-only model and the dialog says nothing (`agent-dialog-files-Text__chromium-light-1440.png`). The owner wants honest states; the user only learns in the Playground that "This model cannot process images." Fix: in `AgentFileSwitches.tsx` take `capabilities.input_modalities` and, when Image upload is on and the model lacks image input, show a help line under it in the same small text: "The selected model cannot read images. Uploads are blocked until you pick a model with Image input." (The component comment says switches deliberately say nothing about the model; this is a product call for the owner.)
- **Minor. The card mixes two ideas.** "Files" with the "Edit files" button and "No files attached" (library files given to the agent) sits above the three upload switches in one card. A new user reads "Image upload" as part of attaching library files. Fix: split into "Library files" and "Chat files" headings in `AgentConfigDialog.tsx`, or rename the switches' group "Files in chat".
- **Minor. Naming.** The owner's brief calls the first switch Media upload; the UI says Image upload. Keep one name across the dialog, composer hint ("Turn on Image upload…"), and docs.
- **Minor. Switch hint text is 10.5px `ink-subtle`.** Same contrast concern as section 3. In dark mode the off-state switch (`agent-dialog-files-Text__chromium-dark-1440.png`) has a grey thumb on a slightly lighter grey track; the off state is hard to tell from disabled. Raise the off-track contrast in `ui/Controls.tsx`.
- **Polish. Convention check.** The dialog closes on save with a toast (verified by the pattern in the code, not exercised here). The Text and Plain dialogs match Vision's layout, which is good.

## 5. Playground composer, attach button and attachment strip

Screens: `composer-empty-vision/text/plain__<tag>`, `composer-attach-focus__chromium-light-1440.png`, `composer-ready__chromium-dark-1440.png`, `composer-err-large/type/many__chromium-light-1440.png`, `composer-err-many__firefox-dark-1440.png`, `composer-err-many__chromium-light-390.png`, `composer-image-on-text__chromium-light-1440.png`, `composer-image-on-plain__chromium-light-1440.png`.

Good: the attach button disables with a sentence explaining why for Plain ("Turn on Image upload or Document upload in the agent's Files settings.") and for the Text agent ("This model cannot process images."). The remove buttons have per-file labels. Pasting and dropping are supported. Error sentences are plain.

- **Blocker (mobile). The Playground is unusable at 390.** `composer-err-many__chromium-light-390.png`, `pg-thread-sent__chromium-light-390.png`: the three panes sit side by side, the page scrolls sideways, the message box is about 25px wide, the Send button and the OpenUI note wrap one word per line, and attachment chips collapse into thin vertical bars. This predates the file work, but the new chips and strip cannot work on a phone. Fix: in `components/playground/SessionPane.tsx`/`AgentPane.tsx` and the page layout, stack the panes below `md` (agent and session lists in a drawer or a top select; thread and composer take full width).
- **Major. Errored files lose their name.** `composer-err-large__chromium-light-1440.png`: "This image is larger than 10 MB." has no file name and no thumbnail, and two identical "You can attach up to 10 images per message." chips appear for two files. `ComposerAttachments.tsx` renders the name only for `kind === 'document'`. Fix: always render the filename (truncated) above the error, for both kinds.
- **Major. Errors are not announced.** The strip and the hint below the box (`ThreadPane.tsx`, `<p className="mt-1 text-[10.5px]">`) have no `role="status"`/`aria-live`. A screen-reader user attaching a bad file hears nothing. Fix: wrap the errors in `role="alert"` (the per-item message) and put `aria-live="polite"` on the hint line.
- **Major. Attach button has no visible focus indicator.** `composer-attach-focus__chromium-light-1440.png` shows no ring after `focus()`. The class list in `ThreadPane.tsx` has `disabled:opacity-50` but no `focus-visible` style, unlike the textarea (`focus:ring-2`). Fix: add `focus-visible:ring-2 focus-visible:ring-ring` to the button (and the Remove button in `ComposerAttachments.tsx`).
- **Minor. Touch targets.** The attach button is about 30px and the Remove X about 20px (`p-1` on a 12px icon), under the 36px target the design notes set. Fix: `p-2.5` on attach; `p-2` on Remove, or a 32px hit area.
- **Minor. The strip grows without limit.** Eleven files plus errors take about 300px of height and squeeze the thread (`composer-err-many__chromium-light-1440.png`). Fix: cap the strip with `max-h-40 overflow-y-auto` in `ComposerAttachments.tsx`.
- **Minor. Error items look like normal items.** A failed file has the same grey card and file icon with red text; only colour tells them apart (fails WCAG "not colour alone"). Fix: use `AlertCircle` instead of `FileText` and a `border-status-error` border for `status === 'error'`.
- **Minor. Long error text.** The unsupported-type sentence runs four lines (`composer-err-type__chromium-light-1440.png`). Shorten to "Not supported. Use an image, PDF, Word, Excel, PowerPoint, CSV, text or Markdown file." in `lib/chatUploads.ts` (`UNSUPPORTED_TYPE`).
- **Minor. The uploading state is indistinguishable from ready for images.** `composer-uploading-or-ready__<tag>` vs `composer-ready__<tag>`: an uploading image shows a thumbnail, with the spinner only on the right edge; ready shows no check or size. Fix: dim the thumbnail with an overlay spinner until `status === 'ready'`, and show size for images too.
- **Minor. Hints at 10.5px `ink-subtle`.** "This model cannot process images." (`composer-image-on-text__chromium-light-1440.png`) is easy to miss and also does not say that documents still work for this agent. Fix: "This model cannot read images. You can still attach documents." (`ThreadPane.tsx` `attachNote`), 11px, `ink-muted`.
- **Minor. The attach button looks disabled whenever there is no session**, so the first impression of the empty Playground is a greyed paperclip (`explore-playground`-style state, `pg-agent-selected__<tag>`). The hint is hidden until a session exists (`session && …`). Fix: show the reason even without a session, or enable the button after the session is created automatically.
- **Polish. No drag-over feedback.** The footer accepts drops (`onDragOver` only calls `preventDefault`), but nothing highlights. Add a dashed ring state on drag.
- **Polish. The paperclip (`h-3.5`) is smaller than other toolbar icons (16px).**

## 6. Sent message with attachments and file chips

Screens: `pg-thread-sent__chromium-light-1440.png`, `pg-thread-sent__chromium-dark-1440.png`, `pg-thread-bottom__<tag>`, `chip-nopreview-letter.docx__chromium-light-1440.png`.

Good: images show as thumbnails; documents as chips with size and "Expires 31 Dec 2026"; generated files sit under the reply; the expired file reads "no longer available"; long names truncate with a tooltip.

- **Major. Chip action buttons have non-unique names.** Every chip exposes "Preview", "Download", "Save to library" (`AttachmentChips.tsx` `Chip`). A screen reader lists nine identical "Download" buttons. Only the thumbnail variant has a per-file label. Fix: `aria-label={\`Download ${file.filename}\`}` etc., or group each chip as a `role="group"` named by the file.
- **Major. Chips are not a list and have no landmark.** The container is a `div` of `div`s. Fix: `<ul aria-label="Attachments">` with `<li>` as `ComposerAttachments` already does.
- **Minor. Text size.** Chips use `text-[11.5px]` with `ink-subtle` meta, and each row carries three text-button actions, which is wide (up to 540px) and wraps awkwardly on small screens. Consider icon buttons with tooltips and labels for assistive tech, as the Activity tables do.
- **Minor. One generic file icon for every type.** `FileText` is used for PDF, spreadsheet, document and text alike. Use a type-aware icon (`FileSpreadsheet`, `FileImage`, etc., all in lucide) in `AttachmentChips.tsx`.
- **Minor. No indication of why a type has no Preview.** DOCX shows only Download and Save (`chip-nopreview-letter.docx__chromium-light-1440.png`). That is by design, but users cannot tell it is on purpose. Add a muted "No preview" label or a title on the row.
- **Minor. Expiry copy.** "Expires 31 Dec 2026" says nothing urgent when one day is left (`letter-final-with-a-very-long-file-name…` expires in a day, `pg-thread-sent`). Consider "Expires tomorrow" within 3 days, in the same plain text.
- **Minor. The expired chip is correct but inert.** "no longer available" has no explanation of the 30-day rule. Add a title: "Files are kept for 30 days."
- **Polish. User messages with attachments float above the message text in a separate column**; the thumbnail group and the document list sit at different left offsets (`pg-thread-sent__chromium-light-1440.png`, top rows). Align to one column.
- **Polish. Thread top row is clipped under the header on scroll (`pg-thread-sent`)** because the message list has no top padding after the sticky header.

## 7. Preview dialog: image, PDF, text/Markdown/JSON, CSV/XLSX, download-only

Screens: `preview-photo.png__<tag>`, `preview-report.pdf__chromium-light-1440.png`, `preview-readme.md__chromium-light-1440.png`, `preview-notes.txt__<tag>`, `preview-data.csv__chromium-light-1440.png`, `preview-book.xlsx__<tag>`, `preview-keyboard-focus__<tag>`, `preview-report.pdf__firefox-light-1440.png`, `preview-data.csv__chromium-light-390.png` (gone state, see harness note).

Good: title, size and expiry in the header; Download, Save to library and a single black Close in the footer; the table preview has a header strip and a "Preview truncated. Download for the full file." label; the Markdown view is clean and safe.

- **Major. Focus does not move into the dialog.** The probe printed `inDialog: false` with focus still on the opener button behind the overlay (Chromium: "BUTTON Preview"; Firefox: the session button). `ui/Modal.tsx` sets `role=dialog` and `aria-modal` and handles Escape, but does not move focus in, trap Tab or return focus on close. Keyboard and screen-reader users tab through the page behind the dialog (`preview-keyboard-focus__chromium-light-1440.png`). Fix: in `Modal.tsx` focus the dialog (or its first control) on open, trap Tab/Shift-Tab, restore focus to the opener on close. This affects every modal in the app.
- **Minor. Title via `aria-label` only.** `aria-labelledby` is null (`label: data.csv`). Fine for naming, but the description (size, expiry) is not exposed. Add `aria-describedby`.
- **Minor. Numbers are left-aligned and in the sans face.** `preview-data.csv__chromium-light-1440.png`: the `id` and `amount` columns are left-aligned proportional text, against the design rule "numeric columns right-aligned in mono". Fix: in `preview/TableViewer.tsx` right-align and apply `font-mono tabular-nums` to columns whose cells are all numeric.
- **Minor. The truncation label gives no scale.** "Preview truncated. Download for the full file." does not say how many rows or sheets are shown. Fix: "Showing the first 200 of 399 rows." if the server reports totals (`TablePreview.note`).
- **Minor. The table has no caption or `aria-label`**, and the scrollable region is not focusable, so keyboard users cannot scroll it. Add `tabIndex={0}` with `aria-label="<file> preview"` on the scroll container.
- **Minor. Dialog height jumps by type.** Image, PDF, text and table dialogs are 300 to 760px tall (`preview-readme.md` vs `preview-report.pdf`), so the footer moves. Use a fixed min height, as the PDF already has.
- **Minor. PDF.** In Chromium the embedded viewer shows the storage UUID as the document name ("70db07bb-075c…") and a dark toolbar inside a light dialog (`preview-report.pdf__chromium-light-1440.png`), and the bottom edge of the frame runs into the footer without padding. Pass the filename (`#toolbar=1&view=FitH` does not set it; serving `Content-Disposition: inline; filename=` from the preview endpoint does). In headless Firefox the viewer is missing and a foreign purple "Open PDF" button appears (`preview-report.pdf__firefox-light-1440.png`). That may be headless-only, but provide an own fallback with a Download button in `preview/PdfViewer.tsx`.
- **Minor. The Save to library toast appears while the dialog stays open** (`save-library-after__chromium-light-1440.png`). The toast is top right and uses the right component (title plus filename, close X), but the dialog does not close or change state, so a second click can save a duplicate. Fix: after success, change the button to a disabled "Saved to library" in `FilePreviewDialog.tsx`, or close the dialog per the owner's close-on-save convention.
- **Polish. The toast overlaps the dialog's upper-right corner and the close X.** Offset the stack when a modal is open or raise the toast z-order cleanly (`save-library-after__<tag>`).
- **Polish. The gone state is a bare sentence** (`preview-data.csv__chromium-light-390.png`): "This file is no longer available." Add why and what to do: "It may have expired (files are kept for 30 days) or been deleted."
- **Polish. Dark mode** previews look consistent (`preview-data.csv__chromium-dark-1440.png`).

## 8. Activity cards: delivered, not delivered, expired

Screens: `pg-thread-sent__chromium-light-1440.png`, `pg-thread-sent__chromium-dark-1440.png`, `pg-thread-bottom__<tag>`.

Good: delivered files show as chips under the reply and no duplicate card, as designed. The not-delivered card has a warning icon, a title and one line per file. Dark mode contrast is acceptable.

- **Major. Raw reason codes leak.** "huge.xlsx: too_large" is shown verbatim. `NOT_DELIVERED_LABELS` in `lib/filePreview.ts` knows only four reasons, but the kernel emits more (`invalid_format`, `zip_limits`, `bad_name`, `not_utf8`, `pixel_cap`, `output_cap_files`, `output_cap_bytes`, `encrypted`, `macro_file` in `backend/app/services/sandbox/fileops/reasons.py`). Anything else prints snake_case. Fix: add a plain-words label for each (for example `output_cap_bytes`: "this run produced more data than can be delivered", `macro_file`: "macro-enabled files are not delivered", `encrypted`: "encrypted files are not delivered"), keep the fallback readable ("the file could not be delivered").
- **Minor. Wording style is inconsistent.** Labels run on lower case after a colon and mix tenses ("this file type is not delivered", "the sandbox stopped…"). Use one pattern ("Name: reason sentence.").
- **Minor. The card is 11.5px warning text on a tint**, with a list bullet indent that does not align with the heading icon. Use the shared callout styles from `ui/Feedback.tsx`.
- **Minor. Not-delivered sits above the reply text, delivered sits below it.** The outcome of one action is split across the message (`pg-thread-sent`). Place both together, next to the files.
- **Polish. The card is not a live region or a list landmark.** Add `role="status"` for streamed runs.

## 9. Save to library flow

Screens: `save-library-click__<tag>`, `save-library-after__chromium-light-1440.png`, `save-library-after__chromium-dark-1440.png`.

- Good: success toast "Saved to library" with the file name, top right, dismissible.
- **Minor. No progress or disabled state during the save.** The button is clickable while the request runs (`FilePreviewDialog.tsx`, `AttachmentChips.tsx`); double clicks may create copies. Disable and show a spinner while saving, and show "Saved" after.
- **Minor. The toast does not say where the file went** or link to Files. Add "Open in Files" action text, or "Saved to library root."
- **Polish. Chips still offer Save to library after saving**, so users cannot tell what was saved. Show "In library" once saved.

## 10. Loading, empty, error states summary

- Loading: table and PDF viewers show a spinner only (`TableViewer.tsx`); good. The image thumbnail loads lazily with an empty box, no skeleton (`AttachmentChips.tsx`, `Thumbnail`). Add a placeholder tile.
- Empty: "Send a message to start this session." and the Plain agent's attach hint are fine.
- Error: the preview `ProblemNotice` is plain text with Retry; the composer errors lack names (section 5).

## 11. Cross-browser notes

- Chromium and Firefox render the same layouts. The only difference seen was the PDF viewer (section 7). No Firefox-only layout break was found.

## 12. Convention checks

- Config dialogs close on save with a top-right toast: the toast stack and position match; I did not save an agent in this audit.
- Provenance text: very small, light, colourless, no icon. Met.
- Colour tokens: warning and error tints come from the shared tokens; no off-palette colour was found in the app UI. The only foreign colour is the Firefox PDF fallback button.

---

## Top 10 (ranked)

1. **Blocker:** Playground is unusable at 390 px (message box about 25px, chips become bars). `components/playground/*` layout, `ThreadPane.tsx`.
2. **Major:** Modal does not move or trap focus and does not restore it, so all dialogs including the preview are keyboard-hostile. `components/ui/Modal.tsx`.
3. **Major:** Kernel "not delivered" reasons leak as snake_case (`too_large`, `output_cap_bytes`, `macro_file`, …). `lib/filePreview.ts`.
4. **Major:** Agent dialog switches collapse into half-moons on mobile. `AgentFileSwitches.tsx`, `ui/Controls.tsx` (`shrink-0`).
5. **Major:** Mobile sidebar drawer shows no labels, so the Workflows Deprecated badge never appears. `components/layout/Sidebar.tsx`.
6. **Major:** Rejected files lose their names in the composer strip, and errors are not announced to screen readers. `ComposerAttachments.tsx`, `ThreadPane.tsx`.
7. **Major:** Chip action buttons are unnamed duplicates ("Download" x9) and the chip row is not a list. `AttachmentChips.tsx`.
8. **Major:** The attach button (and Remove X) have no visible focus style and small targets. `ThreadPane.tsx`, `ComposerAttachments.tsx`.
9. **Major:** The agent dialog says nothing when Image upload is on but the model cannot read images. `AgentFileSwitches.tsx` (product decision for the owner).
10. **Minor:** Model dialog rows collapse on mobile and the unconfirmed-input message is too faint. `ModelRow.tsx`.

Also worth a look soon: numeric columns in the table preview (right-aligned mono), Save to library gives no in-dialog state change, and the Workflows editor still shows an enabled Save.
