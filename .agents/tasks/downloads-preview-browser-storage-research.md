# Downloads, previews and browser storage for generated files: research report

Read-only research. Nothing in the repo was edited. Claims are marked **[verified]** (read in a primary source during this run), **[unverified]** (general knowledge or secondary source, test before relying on it) or **[must test]** (behaviour on B2 that the docs do not settle).

## 1. Summary

**Recommended v1**

1. **Serve bytes through FastAPI, not presigned URLs.** The repo already does this in `backend/app/routers/files.py::download_document` (line ~448), with `Content-Disposition: attachment`. Keep that route and add an `inline` preview mode for an allow-list of types only. The proxy keeps auth, the 30-day expiry and workspace checks in one place, and avoids two B2 uncertainties (below). B2 egress is free up to 3x average monthly storage, so with 30-day retention cost is not the constraint.
2. **Do not rely on B2 lifecycle rules alone for the 30-day rule.** B2 maps S3 `Expiration` to *hide*, not delete. Real deletion needs a paired `NoncurrentVersionExpiration` rule, runs once a day, and a hidden file stays downloadable by file ID and billed until deleted. Store `expires_at` in the database and enforce it in the API. Lifecycle only reclaims storage.
3. **`S3Storage.delete_file` will leave old versions on B2.** B2 buckets are always versioned. A plain S3 delete adds a hide marker and keeps the data. A noncurrent-version rule is needed or deletes will not free space.
4. **Expiry needs its own key prefix.** `build_storage_key` gives `workspaces/{ws}/files/{doc}`. B2 lifecycle filters allow only a prefix (no tags, no size, no overlapping prefixes). An expire-after-30-days rule on `workspaces/` would also delete the library files from the Files page. Generated files need their own prefix, for example `workspaces/{ws}/generated/{id}`, and a rule on a prefix that does not cover the whole workspace tree. Because the workspace id leads the key, this needs one rule per workspace, or a leading `generated/` segment. Owner decision (section 9).
5. **Preview per type**: images, PDF, txt/md/csv/json natively in the browser; XLSX and CSV as a server-built read-only table; DOCX and PPTX download-only in v1 (optional server-side LibreOffice to PDF later). Never use the Microsoft or Google online viewers (they need a public URL).
6. **Do not cache file bytes in the browser in v1.** Keep metadata in TanStack Query memory. If caching is wanted later, use the Cache API or IndexedDB with a small cap, keyed by document id, purged on logout and on 404/410, and never call `navigator.storage.persist()`.

## 2. Part A: Backblaze B2 downloads

### 2.1 S3 presigned GET URLs

- B2 supports presigned URLs for download and upload, generated with AWS SDKs, CLI or s3cmd. [verified: https://www.backblaze.com/docs/cloud-storage-s3-compatible-api]
- The S3-compatible API accepts only SigV4. SigV2 is not supported. [verified: https://www.backblaze.com/apidocs/introduction-to-the-s3-compatible-api]
- Max expiry: SigV4 presigned URLs are capped at 604800 s (7 days) by the AWS signing spec [unverified for B2 specifically; Backblaze's own boto3 sample defines `WEEK_IN_SECONDS = 604800`: https://github.com/backblaze-b2-samples/b2-python-s3-sample/blob/main/sample.py]. Mokinjay would use minutes, not days.
- Master application key cannot be used with the S3 API; an application key is required. [verified, same intro page]
- Response header overrides: the B2 `S3 Get Object` page lists these query params: `response-cache-control`, `response-content-encoding`, `response-content-language`, `response-content-type`, `response-expires`, `partNumber`, `versionId`. **`response-content-disposition` is not listed.** [verified: https://www.backblaze.com/apidocs/s3-get-object]. Whether B2 honours it is **[must test]**. A third-party downloader changelog mentions checking both `b2ContentDisposition` and `response-content-disposition`, which hints that the native name is what B2 uses ([secondary] https://github.com/ashleykleynhans/civitai-downloader/releases).
- A fallback if the override is ignored: set `ContentDisposition` when uploading (`put_object`). Whether B2 stores and returns it via the S3 API is **[must test]**.
- Signed URLs carry the signature in the query string, so they can leak through browser history, logs, `Referer` and chat/support screenshots. Mitigate with short expiry (60 to 300 s), `Referrer-Policy: no-referrer` on the SPA, and issuing a URL per click.
- The client in `s3.py` forces `addressing_style: path` [verified: `backend/app/services/storage/s3.py` line 42], which also works for presigning with B2 (B2 accepts path style, per the comment in that file). Neon Object Storage presigning behaviour was not researched.

### 2.2 B2 Native API download authorization

- `b2_get_download_authorization` returns a token scoped to a **file name prefix** in one bucket. Duration 1 s to 604800 s (1 week). Needs the `shareFiles` capability. [verified: https://www.backblaze.com/apidocs/b2-get-download-authorization]
- Optional `b2ContentDisposition`, `b2ContentType`, `b2CacheControl`, etc. If present, the download request **must send the same value**, which pins the filename and disposition into the token. [verified, same page]
- The token works with `b2_download_file_by_name` only, as an `Authorization` header or `?Authorization=` query param (capital A, rest lower case). `b2_download_file_by_id` cannot be used on a private bucket from a browser. [verified: https://www.backblaze.com/docs/cloud-storage-cross-origin-resource-sharing-rules]
- Native `b2_download_file_by_name` accepts a single byte range only and notes `bytes=0-` support is better through the S3 API. [verified: https://www.backblaze.com/apidocs/b2-download-file-by-name]
- Cost: this adds a second client (Native API, `b2sdk` or raw HTTP) next to boto3, and it does not apply to the Neon backend. The S3 path keeps one code path for both backends.

### 2.3 Proxying through FastAPI

- Existing code buffers the whole object: `data = await get_storage().download_file(...)` then `Response(content=data)` [verified: `files.py` lines ~461-474]. Fine for the 95 MiB upload cap but it holds the file in RAM per request. If previews grow, switch to `StreamingResponse` over a boto3 `get_object` body read in a thread (boto3 is sync; `s3.py` already uses `asyncio.to_thread`).
- Bandwidth: every byte crosses the API host twice (B2 to API, API to browser). B2 to API egress counts against B2's free allowance: "free egress up to 3x average monthly storage, any extra $0.01/GB" [verified: https://www.backblaze.com/cloud-storage/transaction-pricing]. With a 30-day window, stored volume stays small, so the allowance scales with it. Class A/B/C API calls are free for pay-as-you-go. [secondary snippet: https://help.backblaze.com/hc/en-us/articles/217667478-Understanding-B2-Pricing-Structure]
- Range requests: B2 S3 GET returns `Accept-Ranges: bytes` [verified, S3 Get Object page]. A proxy must forward `Range` and return 206 itself for PDF viewers and media to seek. The current route does not. For files under a few MB this does not matter.
- Cloudflare: B2 and Cloudflare are Bandwidth Alliance partners with free transfer between them. For a private bucket Backblaze documents a Cloudflare Worker that signs requests, and notes you must set `Cache-Control` in bucket info because Cloudflare does not cache requests carrying an `Authorization` header. [verified: https://www.backblaze.com/docs/cloud-storage-deliver-private-backblaze-b2-content-through-cloudflare-cdn]. That page is marked `stale: true` in its front matter. A CDN suits public, cacheable assets, not per-user 30-day files. Skip for v1.

### 2.4 CORS for browser fetches from another origin

- B2 CORS rules apply to listed `allowedOperations`. S3 ones map one-to-one to HTTP methods (S3 Get Object, Head Object, Put Object, Delete Object), native ones are `b2_download_file_by_name`/`by_id`. First matching rule wins, up to 100 rules, each under 1,000 bytes, preflight cache max 86,400 s. [verified: CORS page above]
- S3 `PutBucketCors`, `GetBucketCors`, `DeleteBucketCors` are supported. Rules set via the Native API cannot be edited through the S3 API and `GetBucketCors` does not show them. [verified, same page]
- Private buckets: browsers strip custom headers in CORS preflights, so the Native token must travel in the query string. B2 refuses preflights that use the account token. [verified, same page]
- **Relevance:** an `<a href>` or `window.open` to a presigned URL needs no CORS. `fetch()`/XHR from the SPA to B2 (needed for a blob-URL preview or for client-side parsing of XLSX) does need a bucket CORS rule with the SPA origin. The proxy design avoids this because the browser talks to the API, which already has `CORSMiddleware` with `allow_origins=[settings.FRONTEND_URL]` [verified: `backend/app/main.py` lines 94-95].

### 2.5 Lifecycle, versions, hide markers

Sources: https://www.backblaze.com/docs/cloud-storage-lifecycle-rules, https://www.backblaze.com/apidocs/s3-put-lifecycle-configuration, https://www.backblaze.com/apidocs/s3-get-lifecycle-configuration, https://www.backblaze.com/blog/lifecycle-rules-now-supported-through-s3-compatible-apis/ (all [verified]).

- `PutBucketLifecycleConfiguration` is supported. Mapping: S3 `Expiration` to B2 **hide**; `NoncurrentVersionExpiration` to B2 **delete**; `AbortIncompleteMultipartUpload` to cancel unfinished large files.
- Supported: `Expiration.Days`, `ExpiredObjectDeleteMarker=true`, `NoncurrentVersionExpiration.NoncurrentDays`, `AbortIncompleteMultipartUpload.DaysAfterInitiation`, `Filter.Prefix`, `Status=Enabled`. Not supported (400 `NotSupported`): transitions, `Expiration.Date`, tag/size/`And` filters, `NewerNoncurrentVersions`, disabled rules, overlapping prefixes, unversioned buckets.
- Each `Expiration` (hide) rule must be paired with a same-prefix `ExpiredObjectDeleteMarker=true` rule.
- Rules run **once per day**, minimum one day, based on upload timestamp. Zero is not allowed. So "30 days" means deleted somewhere between 31 and 32+ days depending on the pair of rules.
- Hidden files stay downloadable by file ID and count toward storage until the delete step runs. [verified, lifecycle docs, Example 1/2]
- A correct "gone after ~30 days" configuration needs two actions for the generated prefix: hide at 30 days (`Expiration`) and permanently delete soon after (`NoncurrentVersionExpiration`, e.g. `NoncurrentDays: 1`), plus the delete-marker rule.
- Do not mix S3 and Native management of lifecycle rules. Backblaze says use one method and that using the web console or `b2_update_bucket` regenerates rule IDs. [verified, Put Lifecycle page]
- Object Lock blocks lifecycle deletion on locked versions. Not relevant unless enabled.
- Old note: B2 warns that millions of versions of the same object degrade deletes and listing. Mokinjay keys are UUID-based, so this does not apply.
- **Hide vs delete in code:** an S3 `DeleteObject` on B2 creates a hide marker only (buckets are versioned by default [verified: S3 intro page, "Differences from AWS S3"]). Disk space is freed only by the noncurrent rule or by deleting the specific `VersionId`. If Mokinjay wants immediate deletion (user deletes a file), `delete_file` should delete versions explicitly. [inference from the docs]
- **Object metadata and tagging:** Object Tagging is **not supported**; IAM roles and website config also not. [verified: S3 intro page] Do not design around S3 tags to mark expiry or file kind. User metadata (`x-amz-meta-*`) via `put_object(Metadata=...)` is plain S3 and likely works [unverified], but the `documents` table is already the index, so keep metadata there.

### 2.6 Security of serving untrusted files

General web-platform practice [unverified unless a link is given, but standard]:

- Force `Content-Disposition: attachment` for everything not on the preview allow-list. MDN: `inline` is the default and means the browser may display it; `attachment` means download. A `download` attribute on `<a>` does not defeat `inline` by itself when a response header says otherwise. Note the header's `filename` overrides the `download` attribute. [verified: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Disposition]
- `X-Content-Type-Options: nosniff` on every file response, and set `Content-Type` from the server's own detection, not the upload's claimed MIME.
- Never serve user-controlled HTML, SVG, XML or JS inline from the app origin. SVG and HTML execute script when navigated to directly. Serve those as `attachment`, or as `text/plain`, or from a separate origin.
- `Content-Security-Policy: sandbox` on file responses gives an opaque origin and blocks scripts, forms and popups. It is a document directive and is not honoured in a `<meta>` tag. [verified: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/sandbox] Caveat: Chrome refuses to render its PDF viewer in a sandboxed frame (the plugin is denied in sandboxed iframes) [source: https://issues.chromium.org/41131921, a Chromium bug thread, treat as indicative]. So **do not put the sandbox CSP on PDF responses**. Use it on text/plain, CSV, and any HTML-like content you choose to show.
- Separate origin for user content: a dedicated domain (for example `files.example.com` or the B2 host itself) means scripts in a served file cannot read the SPA's cookies or `localStorage`. A presigned B2 URL is cross-origin by construction. The proxy route is not. This is the main security argument for presigned URLs, and it is why the proxy must restrict `inline` to types that cannot run script.
- Presigned-URL leakage: see 2.1.
- Existing helper `_header_safe_filename` in `files.py` (lines ~66-75) already blocks header injection. Reuse it and add RFC 5987 `filename*` for non-ASCII names (MDN recommends both).

## 3. Part B: previewing files in the browser

### 3.1 What Chrome and Firefox render natively

[Mostly general knowledge; confirm in the two target browsers before shipping.]

| Type | Chrome | Firefox | Note |
|---|---|---|---|
| PNG, JPEG, GIF, WebP | inline | inline | Safe as `<img>` from a blob URL or the proxy. |
| SVG | inline as image; scripts run if navigated to directly | same | Only as `<img>`, never `<iframe>`/`<object>`, or force download. |
| PDF | built-in PDFium viewer | built-in PDF.js viewer | Works in `<iframe>`/`<object>`/`<embed>`. Chrome blocks it in sandboxed iframes (2.6). |
| TXT, MD, JSON | text rendered as plain text if `Content-Type: text/plain` or `application/json` | same | Markdown is not rendered by the browser. Render client-side with the existing `react-markdown` stack (already in the repo) or show raw. |
| CSV | commonly offered as a download | commonly offered as an open/save prompt | Do not count on the browser. Render yourself. |
| XLSX, DOCX, PPTX | download only | download only | No native preview. |

`Content-Disposition: inline` plus a previewable type triggers rendering. `attachment` triggers download in both browsers (MDN above).

### 3.2 Embedding

- `<iframe src=blob:...>` with `type=application/pdf` works for PDFs in both browsers when the iframe is not sandboxed. A `blob:` URL inherits the creating page's origin, so a PDF there is same-origin with the SPA. The PDF viewers run in their own contexts, but any HTML mistakenly typed as a blob would execute in the app origin. **Only create blobs after the server has confirmed an allow-listed type, and set the blob's `type` explicitly.**
- Sandboxed iframes (`sandbox=""`) protect against script in HTML/SVG but break Chrome's PDF viewer (2.6). Choose per type: sandbox for text-like content, no sandbox for PDFs from a trusted-by-allow-list path.
- `frame-ancestors` (CSP) or `X-Frame-Options` on the API response controls who may embed the file. If the API origin differs from the SPA, `frame-ancestors <spa-origin>` is needed or the iframe is blocked. Set it deliberately.
- `data:` URLs: avoid for files. Size-limited in practice, and top-level navigation to data URLs is blocked in Chrome. Use blob URLs and `URL.revokeObjectURL` on unmount. [unverified details]
- The existing app already sets a CSP meta tag limiting `img-src` to self, data: and blob: (per `.kiro/steering/conventions` wording). Previews need `frame-src`/`object-src` to allow `blob:` or the API origin, and `img-src` already allows `blob:`.

### 3.3 Client-side libraries for Office formats

Registry data pulled from npm during this run (latest tag; `unpackedSize` is the package tarball size, not the gzipped bundle):

| Package | Latest | Licence | Unpacked | Last publish | Notes |
|---|---|---|---|---|---|
| `xlsx` (SheetJS) on npm | 0.18.5 | Apache-2.0 | 7.5 MB | — | **Stale on npm.** Affected by prototype pollution (CVE-2023-30533, fixed 0.19.3) and ReDoS (CVE-2024-22363, fixed 0.20.2). Fixed builds only from `https://cdn.sheetjs.com`, current 0.20.3 per the docs. [verified: https://docs.sheetjs.com/docs/getting-started/installation/frameworks, https://github.com/advisories/GHSA-5pgg-2g8v-p4x9] |
| `exceljs` | 4.4.0 | MIT | 21.8 MB | — | No release in over two years. Large. Reads and writes XLSX in the browser. |
| `docx-preview` | 0.4.1 | Apache-2.0 | 0.98 MB | — | Renders DOCX into DOM with layout fidelity. Output is DOM built by the library: treat as untrusted-input code, review hyperlink handling. |
| `mammoth` | 1.13.0 | BSD-2-Clause | 1.7 MB | — | DOCX to semantic HTML. Output is **not sanitised**: always pass through DOMPurify. An AI-platform bounty report describes a DOCX with a `javascript:` hyperlink executing on click in the preview [secondary: https://huntr.com/bounties/c92d75f1-a1a8-4f7a-aa6b-e3280ead8d4a]. A 2026 CVE for an email client attributes XSS to inserting Mammoth/SheetJS output via `innerHTML` unsanitised [secondary: https://www.sentinelone.com/vulnerability-database/cve-2026-93405/]. |
| `pdfjs-dist` | 6.5.438 | Apache-2.0 | 37.6 MB (includes many build variants) | 2026-11-01 | CVE-2024-4367: arbitrary JS via a malicious font when `isEvalSupported` is true, fixed in 4.2.67; mitigate by upgrading or setting `isEvalSupported: false`. [verified: https://github.com/advisories/GHSA-wgrm-67xf-hhpq] |
| `react-pdf` | 11.1.0 | MIT | 0.34 MB | 2026-11-14 | Wrapper over `pdfjs-dist`. Versions below 9 pulled vulnerable pdfjs. [secondary: https://github.com/wojtekmaj/react-pdf/discussions/1786] |
| `dompurify` | 3.5.0 | MPL-2.0 or Apache-2.0 | 1.6 MB | 2026-11-22 | The sanitiser to put after any HTML-producing converter. |

PPTX: no maintained, well-known browser renderer was found in this research. Treat PPTX as server-side conversion or download-only. [gap: not researched in depth]

Third-party notes: Gotenberg (LibreOffice/Chromium conversion service) was not verified; its docs URL tried returned 404. Check https://gotenberg.dev before choosing. Plain `soffice --headless --convert-to pdf` is documented by LibreOffice and runs inside the existing sandbox image pattern.

### 3.4 Server-side options

- **LibreOffice headless to PDF** (inside the existing sandbox, `--network none`): highest fidelity for DOCX/PPTX/XLSX; preview then reuses the PDF path. Costs: cold-start seconds, memory (the sandbox budget queue already models this), a conversion attack surface (macros are not run in conversion, but malformed files can crash it), and extra bytes stored (30-day lifecycle applies to the PDF too, or generate on demand and cache).
- **Server-built table preview** (XLSX/CSV): the backend reads the first N rows/columns of each sheet with the library it already uses for processing, and returns JSON. The SPA renders a plain `<table>` with React text nodes (no `innerHTML`). No script surface, no client library, small payload, easy cell/row caps, honest "preview truncated" label. Loses formatting, charts, formulas (shows cached values only).
- **Server DOCX to HTML**: mammoth equivalents exist server-side too, but the sanitisation burden remains. PDF via LibreOffice is safer for display.

### 3.5 Third-party viewers (flag)

- Microsoft `view.officeapps.live.com/op/embed.aspx?src=` and the Google Docs/Drive viewer fetch the file from **your URL on their servers**, so the file must be reachable by a third party without your auth. Secondary sources confirm the public-URL requirement and a ~25 MB limit on the Google viewer [secondary: https://gist.github.com/tzmartin/1cf85dc3d975f94cfddc04bc0dd399be, https://stackoverflow.com/questions/63425043]. A presigned B2 URL would work technically but **sends user and model-generated content to Microsoft/Google**. **Recommend against for a multi-tenant product handling business documents. Flag to owner as a privacy decision, default no.**

### 3.6 Recommendation per type for v1

| Type | v1 | Why | Tradeoff |
|---|---|---|---|
| PNG/JPEG/GIF/WebP | `<img>` from authenticated fetch to blob URL | Native, no script | Remote image fetch must stay API-origin only (matches current CSP). |
| PDF | `<iframe>`/`<object>` with blob URL of a server-verified `application/pdf`, **no sandbox, no CSP sandbox header** | Native PDFium/PDF.js, zero bundle cost | Chrome and Firefox viewers differ in look. If a unified UI is wanted later: `react-pdf` with `pdfjs-dist` >= 4.2.67. |
| TXT, MD, JSON | Fetch text, show in `<pre>` (JSON pretty-printed), Markdown via existing `react-markdown` (no raw HTML) | Reuses existing renderer, no new dependency | Large files need a size cap and "download for full file". |
| CSV | Server-parsed table preview | Browsers do not render CSV consistently | Row/col caps. |
| XLSX | Server-built table preview (all sheets as tabs, capped) + Download | No client library, no CVE exposure | No formatting/charts. If fidelity is demanded: LibreOffice to PDF in v1.1. |
| DOCX | Download only in v1 (optional LibreOffice to PDF later) | No safe small client path; mammoth needs DOMPurify and still lacks layout | Users cannot preview Word files at first. |
| PPTX | Download only in v1 | No maintained client renderer found | Same. Later via LibreOffice to PDF. |
| SVG, HTML, other | Download only (`attachment`) | Script-capable | None. |

## 4. Part C: browser persistent storage

### 4.1 Facts

All below from MDN unless marked: https://developer.mozilla.org/en-US/docs/Web/API/Storage_API/Storage_quotas_and_eviction_criteria [verified], web.dev persistent storage article [verified: https://web.dev/articles/persistent-storage].

- Data is **best-effort** by default (evictable under storage pressure, LRU by origin, whole-origin deletion all-or-nothing). `navigator.storage.persist()` asks for **persistent** mode (only the user can clear it). `persisted()` reports state. `estimate()` returns approximate usage and quota, padded for cross-origin data.
- Firefox shows a permission prompt for `persist()`. Chrome and Safari decide silently from interaction history and site engagement, no prompt.
- Quotas: Firefox best-effort min(10% disk, 10 GiB group limit), persistent up to 50% of disk. Chromium up to 60% of disk in both modes. Safari about 60% for browser apps (macOS 14 / iOS 17+), plus proactive deletion after 7 days without interaction when ITP is on. Chrome's own research says automatic eviction is rare in practice.
- Private browsing: different quotas, data usually deleted when the window closes.
- Technologies: IndexedDB (structured data, Blobs), Cache API (Request/Response pairs, works without a service worker in window context), OPFS (origin-private file system, fast, for app-owned files), `localStorage`/`sessionStorage` (5 MiB, string-only, **synchronous and readable by any XSS**), File System Access API (`showSaveFilePicker`, user-visible files, Chromium-only, not in Firefox [unverified]; Firefox ships OPFS but not the picker APIs).
- Service workers: needed only for offline or request interception. Not needed here.
- Security: all of these are same-origin, so **any XSS in the SPA reads all of it**. Never store tokens, API keys, or secrets there. Anything cached at rest sits unencrypted on the user's disk profile.

### 4.2 Is client-side caching worth it for Mokinjay?

Arguments for: a re-opened preview skips a round trip through API and B2; offline view.
Arguments against, which dominate here:

- Files are small, already downloadable on demand, and the proxy is fast for same-region B2. The latency saved is small.
- Server-side retention is 30 days and the file may be deleted earlier by the user or expiry. A cache can show a file the server has deleted, which is a correctness and privacy problem (user believes it is gone).
- Shared computers: files may contain sensitive business data. Browser storage survives logout unless the app clears it. The product already treats model output as untrusted and secrets as encrypted at rest; plaintext client copies work against that stance.
- Eviction behaviour differs across browsers (Firefox prompt, Safari 7-day purge), so anything built on it must tolerate misses. A cache that tolerates misses gives no new capability over the network.
- `persist()` is meant for data that exists nowhere else. These files exist on the server.

**Verdict:** skip persistent client caching in v1. Use per-session in-memory state only (TanStack Query for lists, a revoked-on-unmount blob URL for the open preview).

### 4.3 If you add caching later (v2)

- Store: Cache API or IndexedDB (Blob values). Skip OPFS (no benefit for this access pattern) and skip service workers.
- Key: `{workspace_id}/{document_id}` plus the server `ETag`/`updated_at`. Revalidate with `If-None-Match` on open; on 404/410 delete the entry.
- What: only previews (the server-built table JSON, small images), not originals. Cap at about 50 MB total, LRU, drop entries older than 24 hours.
- Do **not** call `persist()`. Let the browser evict.
- Clear on logout, on workspace switch, on a failed session refresh, and expose "Clear cached files" in settings. Detect private mode by `estimate()` quota being tiny and skip caching.
- Send `Cache-Control: private, no-store` on the file routes in v1 so the HTTP cache does not do this implicitly. Confirm the current route sets no caching headers (it sets only `Content-Disposition` and media type [verified: `files.py`]); `no-store` is a deliberate addition.

## 5. Recommended design sketch (v1)

1. **Endpoint**: keep `GET /api/workspaces/{ws}/files/documents/{id}/download` (attachment). Add `GET .../documents/{id}/preview` returning:
   - 415 for types not in the allow-list.
   - For images and PDF: bytes with the **server-detected** MIME, `Content-Disposition: inline; filename*=...`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`. No CSP sandbox for PDF.
   - For text/markdown/JSON: `text/plain; charset=utf-8` with `Content-Security-Policy: sandbox` and nosniff.
   - For CSV/XLSX: JSON `{sheets:[{name, columns, rows, truncated}]}` produced by the backend, with caps (for example 200 rows x 50 columns per sheet, 10 sheets).
2. **SPA**: fetch with the existing auth (Axios), `responseType: 'blob'`, create a blob URL with an explicit type, show in `<img>`/`<iframe>`, and revoke on close. Markdown through the existing renderer. Tables as React text nodes.
3. **Expiry**: add `expires_at` on the generated-file record; the API returns 410 (not 404) after it passes, and a cleanup job calls `delete_file` for expired rows. B2 lifecycle (paired hide + noncurrent-delete + delete-marker rules on the generated prefix, managed only through the S3 API) is the backstop. A scheduled job deletes rows and objects.
4. **Delete semantics**: change `S3Storage.delete_file` to delete all versions of the key on B2 (list versions, delete by `VersionId`), or rely on the noncurrent rule and accept up to a day of retained bytes. Needs an ADR note because ADR-011 describes the interface.
5. **Headers/CSP**: add `frame-src blob:` (and the API origin if different) to the SPA CSP only if iframe previews are used. Keep `img-src` as is.
6. **Later**: LibreOffice-to-PDF for DOCX/PPTX/XLSX inside the sandbox image, reusing the PDF preview path and the sandbox memory budget queue. Presigned B2 URLs for large downloads only after the `response-content-disposition` test passes.

## 6. Tests to run against the real B2 bucket before deciding on presigned URLs

1. `generate_presigned_url('get_object', Params={'Bucket':..,'Key':..,'ResponseContentDisposition':'attachment; filename="x.xlsx"'})`. Does the response carry that disposition? (Docs do not list it.)
2. Does `put_object(ContentDisposition=...)` come back on GET?
3. Presigned GET with `Range: bytes=0-99` returns 206?
4. Browser `fetch()` from the SPA origin to the presigned URL, after `PutBucketCors` with `AllowedMethods GET`, `AllowedHeaders range`.
5. Apply the three-rule lifecycle config on a scratch bucket, and read it back with `GetBucketLifecycleConfiguration`. Check hidden objects remain downloadable by `versionId`.

## 7. Open choices for the owner

1. Do uploaded library files (Files page) also expire after 30 days, or only agent-generated files? This sets the key prefix and the lifecycle prefix.
2. Immediate delete on user delete (all versions), or accept up to about a day of residual bytes?
3. v1 preview scope: is "XLSX as server table, DOCX/PPTX download-only" acceptable, or must Word/PowerPoint preview ship in v1 (then add LibreOffice to PDF)?
4. Presigned URLs now, or proxy only until the B2 tests in section 6 are run? (Recommendation: proxy only.)
5. Separate origin for file content (for example `files.<domain>` pointing at the API) to isolate any future inline types, or keep same-origin with a strict allow-list?
6. Any appetite for Microsoft/Google viewers? (Recommendation: no, privacy.)
7. Client cache: none in v1 (recommended), or a small, logout-purged preview cache in v2?
8. Does the Neon Object Storage backend need the same behaviours? It was not researched; lifecycle and presign semantics may differ.

## 8. Gaps

- Not researched in depth: PPTX browser renderers, Gotenberg docs (URL tried returned 404), Safari behaviour beyond MDN quotas, B2 behaviour for `response-content-disposition`, Neon Object Storage presigning and lifecycle.
- Browser-native CSV/JSON/SVG behaviours in section 3.1 are standard behaviour from memory. Verify in current Chrome and Firefox before finalising the allow-list.

## 9. Sources

- B2 S3-compatible API: https://www.backblaze.com/docs/cloud-storage-s3-compatible-api , https://www.backblaze.com/apidocs/introduction-to-the-s3-compatible-api , https://www.backblaze.com/apidocs/s3-get-object
- B2 lifecycle: https://www.backblaze.com/docs/cloud-storage-lifecycle-rules , https://www.backblaze.com/apidocs/s3-put-lifecycle-configuration , https://www.backblaze.com/apidocs/s3-get-lifecycle-configuration , https://www.backblaze.com/blog/lifecycle-rules-now-supported-through-s3-compatible-apis/
- B2 native: https://www.backblaze.com/apidocs/b2-get-download-authorization , https://www.backblaze.com/apidocs/b2-download-file-by-name
- B2 CORS: https://www.backblaze.com/docs/cloud-storage-cross-origin-resource-sharing-rules
- B2 pricing/CDN: https://www.backblaze.com/cloud-storage/transaction-pricing , https://www.backblaze.com/docs/cloud-storage-deliver-private-backblaze-b2-content-through-cloudflare-cdn
- MDN: Content-Disposition, CSP sandbox, Storage quotas and eviction criteria (URLs inline above); web.dev persistent storage: https://web.dev/articles/persistent-storage
- SheetJS: https://docs.sheetjs.com/docs/getting-started/installation/frameworks , https://github.com/advisories/GHSA-5pgg-2g8v-p4x9
- PDF.js: https://github.com/advisories/GHSA-wgrm-67xf-hhpq
- Chromium sandboxed PDF: https://issues.chromium.org/41131921
- npm registry metadata fetched live for the package table.
- Repo: `backend/app/services/storage/s3.py`, `backend/app/services/storage/base.py` (`build_storage_key`), `backend/app/routers/files.py` (`download_document`, `_header_safe_filename`), `backend/app/main.py` (CORS).
