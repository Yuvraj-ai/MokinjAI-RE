# Builder-verifies: previews (area f)

Start commit: see `previews-start.txt`. Baseline: `previews-baseline.txt`.

| Item | How | Result |
|---|---|---|
| PDF loads in the iframe under the final CSP, Chromium | Scratch stack (API :8011 on scratch DB `mokinjay_fh_verify`, filesystem storage in `/tmp`, Vite :5199), Playwright-core 1.63.0 from the npx cache driving cached `chromium-1243` headless; `securitypolicyviolation` listener installed before load | Pass. Frame `src` is `blob:`, no `sandbox` attribute, no violation; the Chromium PDF viewer rendered the page (toolbar, thumbnail, "Preview PDF" text visible in the screenshot) |
| PDF under the final CSP, Firefox | Same script, cached `firefox-1572` | Pass on CSP: blob frame loaded, no violation. Playwright's Firefox build ships with pdf.js disabled, so the frame shows Firefox's "This PDF can't be displayed here / Open PDF" fallback. Recorded as "iframe loaded, viewer not available in this build"; visual check in a normal Firefox left to the owner |
| Text preview does not execute script content | `notes.md` containing `<img src=x onerror=window.__xss=1>` and `<b>` | Pass, both browsers: shown as text, zero `img`/`b` elements in the dialog, `window.__xss` undefined |
| Hostile CSV cell is text | `cells.csv` with `<script>window.__xss=1</script>` | Pass, both browsers: the cell text contains `<script>`, no script element, `window.__xss` undefined |
| JSON, XLSX tabs, image dialog | `data.json`, two-sheet `book.xlsx`, `anim.gif` | Pass, both browsers: JSON pretty-printed; second sheet tab shows its cell; GIF renders from a blob URL and has no Save to library |
| Size cap (text over 1 MiB) | `big.txt` of 1 MiB + 10 bytes | Pass, both browsers: "Too large to preview" and no fetch |
| DOCX download only; expired and deleted rows | `letter.docx`, an expired and a deleted CSV | Pass: no Preview button for DOCX; both rows say "no longer available" with no buttons |
| User-message thumbnail | `photo.png` linked to the user message | Pass, both browsers: `blob:` src, naturalWidth 64 |
| No CSP violation for the app's own images, fonts and blob frames | Collected violations over the whole pass | Pass: none in either browser |
| No client-side file cache | `indexedDB.databases()` and `caches.keys()` after the pass | Pass: both empty. Unit test `test_no_browser_storage_is_used` covers IndexedDB, Cache API and web storage setItem |
| Google Picker frames | Read `lib/googlePicker.ts`: scripts `https://apis.google.com/js/api.js` and `https://accounts.google.com/gsi/client` (unaffected: no `script-src`), token via GIS popup. Google's Picker guide states the Picker renders in an iframe hosted on docs.google.com; content.googleapis.com is the gapi client proxy frame and accounts.google.com serves sign-in frames; apis.google.com is excluded because it serves scripts only | Three hosts listed explicitly, no wildcard; live Picker not exercised (needs `VITE_GOOGLE_CLIENT_ID`, `VITE_GOOGLE_PICKER_API_KEY`, `VITE_GOOGLE_PROJECT_NUMBER`); flagged for the owner (info message sent, owner action in the decision log) |
| OneDrive | Read `components/files/OneDriveBrowser.tsx`: sets `window.location.href` to the auth URL | Full-page navigation, no frame needed |
| Drift test mutation checks | Frontend `'image/gif'` changed to `'image/bmp'` in `IMAGE_PREVIEW_TYPES`; separately, server-only `image/bmp` added to `_IMAGE_TYPES` | Both made `test_image_text_table_pdf_sets_match_the_server` fail; both restored |
| No area-e/b file or `/v1` changed | `git diff <start> HEAD --name-only -- backend/app \| grep -Ei 'public\|api_key\|chat_files\|file_sweeper\|storage'` | Prints nothing. Backend files changed: `routers/playground.py`, `schemas/playground.py` only |
| Scratch teardown | Servers stopped, `dropdb mokinjay_fh_verify`, `/tmp/fh-previews-storage` removed; ports 8001/5173 untouched | Done |

Seed note: the scratch agent was created after a provider connection and a model row (carried finding 3). The seed email had to use a non-reserved domain (`.local` is rejected by the login schema's email validation).

## Gates (final commit)

- Backend `pytest unit_tests/ -q -m "not docker"`: 2229 passed, 21 skipped, 0 failed, 75 docker deselected (baseline 2218 / 21 / 0). No standing failures in `test_builtin_tools.py` appeared in this run.
- Area tests: `test_playground_attachments.py` 9 passed, `test_preview_type_parity.py` 2 passed.
- Frontend `npm test`: 38 files, 331 tests passed (baseline 200). `npm run build`: ok. `npm run lint`: 40 problems (39 errors, 1 warning), equal to the baseline; none in files this area added.
