# Office-file libraries and LibreOffice for the Mokinjay sandbox: research report

Scope: read-only research. No tracked file was edited. One throwaway Docker container per measurement was run from `python:3.12-slim` (no image was committed or pushed). Dates on web pages reflect what the fetched pages displayed.

## 1. Summary answer

1. **Keep the pure-Python stack for reading, editing and creating files, and add LibreOffice only for the jobs Python cannot do.** Those jobs are: (a) recalculating formulas after an edit, (b) rendering to PDF/PNG so the agent can look at the result, (c) converting legacy `.doc/.xls/.ppt` and ODF to OOXML. Everything else (read, edit, create) is better done with permissive-licence Python libraries.
2. **LibreOffice is the right tool for those three jobs; there is no permissive, smaller alternative that does the same.** The formula engines in Python are either GPL/EUPL (`pycel`, `formulas`), stale (`xlcalculator`, last release 2023) or partial. The alternatives that exist (ONLYOFFICE x2t, Aspose, Spire) are AGPL or commercial. Gnumeric `ssconvert` (GPL) is a binary-only possibility for recalc/convert but has weaker fidelity and I did not measure it.
3. **Measured cost (python:3.12-slim, Debian trixie, LibreOffice 25.2.3.2, Calc+Writer+Impress, `--no-install-recommends`, 2 fonts): +498 MB root filesystem (186 packages), ~0.4 to 0.8 s per small conversion, 190 to 230 MB peak RSS.** The current `mokinjay-sandbox:1` image is 408 MB, so the image would roughly double to ~900 MB. A Calc-only install is 167 packages (size not captured).
4. **LibreOffice has a large CVE record against untrusted documents** (258 advisory entries on the advisories page, many 2026 entries for macros, external links, file disclosure, memory corruption in importers). Confinement is mandatory: `--network none`, fresh throwaway profile per job, macros disabled, external-link stripping, hard timeout and memory cap, read-only root, non-root, plus a pinned and regularly rebuilt LibreOffice. Mokinjay's existing sandbox flags already cover most of this; the additions are listed in section 6.
5. **Do not run LibreOffice in the backend host process** (DeepSeek Harness does, with the Host user's permissions). Run it inside the sandbox container (or a sibling container with the same flags).
6. **Licence flags:** PyMuPDF is AGPL-3.0 (do not use). `docxtpl` is LGPL-2.1, `fpdf2` is LGPL-3.0, `pycel` is GPL-3.0, `formulas` is EUPL-1.1+, `odfpy` is dual Apache/GPL, pandoc is GPL-2.0 (binary only), ONLYOFFICE is AGPL-3.0, Aspose and Spire are commercial. LibreOffice itself is MPL-2.0 (confirmed on libreoffice.org/about-us/licenses; the GitHub mirror mislabels it GPL-3.0), which is acceptable when it is invoked as an external binary and not copied.

## 2. Evidence

### 2.1 Anthropic Agent Skills (anthropics/skills, `skills/{xlsx,docx,pptx,pdf}`)

Read from `raw.githubusercontent.com/anthropics/skills/main/skills/*/SKILL.md` and the `scripts/` folders. The repository has no Dockerfile, so the preinstalled set below is what the SKILL.md files state, not a built image.

| Format | Libraries and binaries named | Notes |
|---|---|---|
| xlsx | `openpyxl`, `pandas`, `markitdown` (pip, "preinstalled"); LibreOffice `soffice` via `scripts/office/soffice.py`; `scripts/recalc.py` | Create/edit with openpyxl; recalc through LibreOffice on a copy, then only computed values are written back into the user's file |
| docx | `docx` (npm, docx-js) to create; `pandoc` to read (`pandoc -t markdown`); edit by unzip, edit `word/document.xml`, rezip; `scripts/office/validate.py` (XSD); LibreOffice to render and to convert `.doc`; Poppler `pdftoppm` | docx-js cannot open existing files |
| pptx | `pptxgenjs` (npm) to create; `python-pptx`, `Pillow`, `defusedxml`, `lxml` (pip) for helper scripts; LibreOffice and `pdftoppm` to render; `react-icons`, `react`, `react-dom`, `sharp` for icons | Edit existing decks by unpack/edit XML/`clean.py`/zip |
| pdf | `pypdf`, `pdfplumber`, `reportlab`, `pypdfium2` (REFERENCE.md), `pdf-lib` and `pdfjs-dist` (JS), Poppler (`pdftotext`, `pdfimages`, `pdftoppm`), `qpdf`, optional `pytesseract` + `pdf2image` | Form filling has two paths (fillable fields vs bounding-box annotations) |

Pitfalls the skills list (condensed):

- **xlsx.** openpyxl writes formulas with no cached values, so `pandas` and `data_only=True` read `None` until recalculated. `data_only=True` then save permanently replaces formulas with literals. `.xlsm` loses macros without `keep_vba=True`. Saving drops text boxes, shapes and slicers. Merged cells: write the anchor only. Post-2007 functions need the `_xlfn.` prefix when written by openpyxl. A green recalc proves formulas evaluate, not that they are right. Percentages stored as fractions. Every new formula needs its own `number_format`. Chart title/legend/axis flags must be set explicitly or Excel may overlay or hide them.
- **xlsx function claim.** The skill says the runtime's LibreOffice cannot evaluate `XLOOKUP`, `FILTER`, `UNIQUE`, `SORT`, `SEQUENCE`. LibreOffice 24.8 added them (Tweakers 24.8.0 release note: FILTER, LET, RANDARRAY, SEQUENCE, SORT, SORTBY, UNIQUE, XLOOKUP, XMATCH). My own test on LibreOffice 25.2.3.2 (below) confirms they evaluate, with the `_xlfn.` / `_xlfn._xlws.` / `_xlpm.` prefixes, but a spilled array fills only the anchor cell in an openpyxl-written file. So the skill's rule is a version artefact of their runtime, and its spill caveat still holds.
- **docx.** Page size defaults to A4. Tables need both `columnWidths` and per-cell `width` in DXA. `ShadingType.CLEAR`, never `SOLID`. Never use literal bullets or `\n`. `ImageRun` needs `type`. Word splits text across runs, so run `merge_runs.py` before string-matching. Use `zipfile.extractall`, not `unzip`, because documents from external parties are untrusted (symlinks). `zip -d output.docx '*/'` removes folder entries that Word has refused. Tracked changes: `w:delText` inside `w:del`; validate that every edit is wrapped.
- **pptx.** Default layout is 10 x 5.625 in. Hex colours without `#` and never 8 digits (corrupts file). pptxgenjs mutates option objects. Negative shadow offset, `outEnd` data labels on stacked charts, and a combo chart missing declared axes all corrupt the file. `rectRadius` only on rounded rectangles. Never reorder `<p:presentation>` children. `python-pptx` cannot duplicate slides, loses run formatting through `text_frame.text`, and fails on SVG/EMF pictures. `pres.company` is written unescaped. Parse with `defusedxml.minidom`, not ElementTree (namespace prefixes get rewritten and the deck corrupts). Do structural edits before content edits.
- **pdf.** Never use Unicode sub/superscript glyphs in ReportLab (render as black boxes); use `<sub>`/`<super>`.

Hardening visible in the reference code (`skills/xlsx/scripts/office/soffice.py`, `recalc.py`):

- Every soffice call gets a fresh temporary user profile (`-env:UserInstallation=file:///tmp/lo_profile_*`); a non-root sandbox cannot use the default profile.
- Before any "draw" conversion (pdf, png, jpg, svg, emf and others), the input package is copied and every `.rels` entry that is a non-internal link other than `http(s):`/`mailto:` is rewritten to `about:blank`. Rels files above 32 MB are replaced by an empty relationships part. XML is parsed with `defusedxml`.
- `SAL_USE_VCLPLUGIN=svp` (headless rendering) and an `LD_PRELOAD` AF_UNIX socket shim when the sandbox blocks `socket(AF_UNIX)`.
- Recalc runs on a copy, under `timeout`, with a Basic macro `calculateAll(); store()` installed in the throwaway profile. Only computed values are written back into the original file, so nothing else in it is rewritten. Exit code is non-zero only for "nothing recalculated"; `errors_found` exits 0.
- It lists formulas LibreOffice cannot evaluate (`not_computed`) separately from errors.

### 2.2 DeepSeek Harness (`/home/imyuvi/projects/deepseek-harness`)

Read: `docs/upgrade-guide/v0.2.2-alpha.3/office-{operation-tools,kit-package,skill-resources}/guide.md`, `docs/tool-catalog.md` (Office section), `packages/document/office-kit/README.md`, `packages/skill/skill-office/assets/office-xlsx/SKILL.md`.

- **Split of responsibilities.** The model reads/edits/creates with Python libraries it is told to use: `openpyxl` and `pandas` for xlsx; `python-docx`, `python-pptx`, `Pillow`, `lxml`, `XlsxWriter`, `numpy` bundled in a managed Python (`load_workspace_dependencies` tool). It calls three typed tools for the things Python cannot do: `office_convert`, `office_recalculate`, `office_render`.
- **Tool contracts.** `office_convert(input, format, sheet?)`: input `doc, docx, odt, xls, xlsx, ods, ppt, pptx, odp`; output `pdf, docx, odt, txt, xlsx, ods, csv, pptx, odp`; returns a temporary file path, input not modified. `office_recalculate(input, format xlsx|ods)`: input `xls/xlsx/ods`. `office_render(input, pages?, sheet?, range?, dpi 24..600 default 144)`: returns images the model can view.
- **Engine.** `@deepseek-ai/libreoffice-kit` (LibreOfficeKit native, WASM fallback), run in the Host process **outside** the shell sandbox and with the Host user's permissions. Their own upgrade guide says deployments that need sandboxed document parsing should omit the tool. This is the opposite of what Mokinjay should do.
- **Output store.** Converted/recalculated files go to an owner-only directory with max bytes, retention time and oldest-first eviction, grouped by session, and are cleaned on session dispose and at startup. `renderImages` has hard caps for image count, pixels, dimension and total bytes.
- **Skill text rules worth copying:** save to a new workbook unless asked to edit in place; check the saved file by reopening it; never export a DataFrame over an existing workbook; never rename `.xls/.xlsb/encrypted/macro` files to `.xlsx`; if recalculation fails, keep the original and report that values were not refreshed; do not replace requested formulas with constants; render only when appearance matters; a blank render means the renderer failed.

### 2.3 Measurements run for this report

Environment: Docker on the dev machine, `python:3.12-slim` (Debian trixie), `--network host` because the host's bridge networking is broken (`veth` creation failed), 2 CPUs, apt installs `--no-install-recommends`. Files: a 2,000-row xlsx with formulas, a one-paragraph docx, a one-slide pptx. Single machine, small files; treat as order of magnitude.

| Measurement | Result |
|---|---|
| Current `mokinjay-sandbox:1` (from `docker images`) | 408 MB (`python:3.12-slim` is 178 MB) |
| Packages for Calc+Writer+Impress (simulate) | 186 newly installed |
| Packages for Calc only (simulate) | 167 newly installed |
| Root FS growth after installing Calc+Writer+Impress + `fonts-liberation` + `fonts-crosextra-carlito` (`du -sx /`) | 124 MB to 622 MB = **+498 MB** |
| Largest installed packages (KiB) | libreoffice-core 119,833; libreoffice-common 48,559; libicu76 37,371; libreoffice-writer 32,645; libreoffice-calc 27,761; iso-codes 23,094; style-colibre 11,778; libreoffice-draw 10,844 |
| Version installed | LibreOffice 25.2.3.2 |
| xlsx to xlsx recalc (2,000 rows), fresh profile | 0.76 s and 0.63 s wall, 227 MB peak RSS |
| docx to pdf, warm profile / fresh profile | 0.38 s / 0.59 s wall, 189 MB / 225 MB peak RSS |
| Recalc correctness | cached `C2000` = 6000, `D2000` = SUMPRODUCT = 5,337,334,000 read back with `openpyxl data_only=True` |
| Function coverage (written by openpyxl with prefixes, recalculated by 25.2.3.2) | `_xlfn.XLOOKUP` 30, `SUM` 15, `_xlfn.TEXTJOIN` "1,2,3,4,5", `_xlfn.LET` 10, `_xlfn._xlws.FILTER` 3 (anchor only), `_xlfn.UNIQUE` 1 (anchor only, no spill), unknown function `#NAME?`, `1/0` `#DIV/0!` |
| `python-calamine` reading the recalculated file | works; returns cached values (it does not calculate) |
| xlsx to xls, pptx to pdf | both produced |
| HTML with a remote `<img>` converted to pdf with network available | took 10.2 s wall (consistent with an attempted fetch to an unroutable address; I did not capture packets, so the cause is inferred) |

Not measured: Calc-only installed size, Java-free vs Java behaviour, memory on large workbooks, parallel conversions, unoserver warm latency (a third-party project, `chfle/word-to-pdf-mcp`, claims ~0.3 s warm; unverified by me).

### 2.4 LibreOffice security record (libreoffice.org/about-us/security/advisories)

The page lists 258 `CVE-` entries across releases from 7.4 to 26.8. Themes from the entries I read (identifiers and titles from the page):

- **Macros and scripting:** CVE-2026-101352 (macros from a document's own shortcuts, menus, toolbars), CVE-2026-101929/101933 (protected Basic libraries), CVE-2026-101930 (HTML document events), CVE-2026-84443 (Base events), CVE-2026-101892 (ODF form-control import code execution), CVE-2025-1080 (macro URL), CVE-2024-3044 (graphic on-click), CVE-2024-6472 (macro signatures).
- **Network and local-file reach from a document:** CVE-2026-63267 (LFI and GET SSRF via Calc csv data provider; a link fetched while the document loaded), CVE-2026-104920 (remote Java via Calc data links), CVE-2026-104933 and CVE-2026-63269 (local file disclosure through embedded media/GStreamer into a PDF export), CVE-2026-63270/63278 and CVE-2024-12426 (environment variable and INI value exfiltration through URLs), CVE-2026-18565 (linked background image fetched in stealth mode), CVE-2026-63266/63268, CVE-2026-87932 (arbitrary file write, including during DOCX export), CVE-2024-12425 (path traversal to .ttf write).
- **Memory corruption in importers:** PPT (CVE-2026-8356), spreadsheet formula compilation (CVE-2026-8357), tracked-changes import (CVE-2026-8358), OOXML text boxes (CVE-2026-6047), PDF import (CVE-2026-63273/63274, 84234), fonts (CVE-2026-63275/63276/18563), EMF/WMF/PICT images, HWP, DXF, dBASE, libvisio (CVE-2026-106535). Several 2026 items credit AI-assisted discovery (Anthropic/Ada Logics), so the rate is not slowing.
- **Version relevance.** Latest fixes are in 26.2.7/26.8.2. The Debian trixie image used above ships 25.2.3.2, which predates most 2026 fixes by the upstream version number. I did not check whether Debian backports each fix into 25.2.3; the owner should treat "image LibreOffice version" as a security-relevant, tracked dependency and verify against the Debian security tracker at build time. Gotenberg avoids this by installing from `trixie-backports`, and rebuilds weekly (its Dockerfile has an `APT_SNAPSHOT` cache-bust).

### 2.5 How others confine LibreOffice

- **Dangerzone** (about page; AGPL-3.0): open the untrusted file inside a container, then a gVisor sandbox inside it, networking disabled, nothing mounted from the host; LibreOffice or PyMuPDF converts to PDF, PyMuPDF rasterises to RGB, only pixel data leaves the sandbox on stdout, and a new PDF is made outside. Security audit (Include Security, December 2023): 0 high, 3 low, 7 informational findings. Its design assumes LibreOffice can be exploited and relies on containment, not on LibreOffice being safe.
- **Stirling-PDF** (PR #8150 "Sandbox LibreOffice", merged): every LibreOffice process runs through `lo-sandbox` that applies Landlock and seccomp before `exec`-ing soffice (only AF_UNIX sockets; `ptrace`, `process_vm_*`, `io_uring` denied; read-only system paths; writable profile/temp only; TCP denied on newer kernels), the unoserver pool runs as a separate unprivileged user, environment variables scrubbed to an allowlist, private TMPDIR, unoserver over a UNIX pipe instead of a TCP port, per-job profile directories, and `STIRLING_LO_SANDBOX=required` refuses to start unconfined. Earlier, advisory GHSA-76hv-h7g2-xfv3 reported SSRF via `/api/v1/convert/file/pdf` using an HTML file with a remote `<img>`, which matches my timing observation above.
- **Gotenberg** (`build/Dockerfile`): Debian 13-slim, non-root user, `tini`, LibreOffice from trixie-backports (writer, calc, impress, draw, math), metric-compatible fonts (Carlito, Caladea, Liberation), a Go service that keeps LibreOffice warm and restarts it, and a separate `lok` (LibreOfficeKit) binary. The Dockerfile itself sets no network restrictions; those are deployment choices.
- **unoserver** (MIT): keeps one LibreOffice instance running and talks UNO over a port or pipe; it removes cold start but a warm long-lived process shares state across jobs, which Stirling mitigates with per-job profiles. The listener must not be reachable from untrusted code.
- **Anthropic skill code** (section 2.1): temp profile, external-link stripping, `timeout`, work on a copy.

### 2.6 Safe-parsing facts verified

- openpyxl docs: "By default openpyxl does not guard against quadratic blowup or billion laughs xml attacks. To guard against these attacks install defusedxml." (openpyxl.readthedocs.io). Installing `defusedxml` is therefore a one-line hardening step.
- `markitdown` (Microsoft README, Security Considerations): performs I/O with the privileges of the process; the `convert()` method accepts local files, remote URIs and streams, so call `convert_local()` or `convert_stream()` only. It also depends on `defusedxml`, `mammoth`, `olefile`, `pdfminer-six`, `pdfplumber`, `python-pptx`, `openpyxl`, `pandas`, `xlrd`, `lxml`, `magika`.
- OWASP CSV/formula injection: cells beginning with `=`, `+`, `-`, `@` (also tab, CR, LF) are evaluated by spreadsheet applications; OWASP warns that quoting mitigations can be undone after Excel re-saves a CSV. This matters when the agent writes user-supplied strings into cells that someone else opens.
- Pillow: decompression-bomb guard `Image.MAX_IMAGE_PIXELS` (default ~89 Mpx warns, twice that errors, per Pillow 5.0 release notes and Pillow docs search results); a GitHub advisory (GHSA-p8hx-v2p6-rp84 / CVE-2026-96636) says the check is enforced only on the first frame of multi-frame MPO/DCX. Set the limit explicitly and turn the warning into an error.
- pypdf: many resource-exhaustion advisories in 2026 (RAM via FlateDecode streams, GHSA-7hfw-26vp-jp8m; infinite loops via cyclic xref/tree/outline/article structures; RunLengthDecode; XFA; CID font width ranges). All are DoS. Pin recent pypdf and run it under the sandbox's memory and time limits. PyPI's own "vulnerabilities" field shows 0 entries on the latest releases of pypdf, pdfminer.six, Pillow, openpyxl, python-docx, lxml, pikepdf, reportlab.
- Not verified by me: whether python-docx/python-pptx configure `lxml` to disable entity resolution. Treat them as needing `defusedxml` pre-scan and size limits until checked.
- PDF JavaScript and embedded files: none of the pure-Python readers executes JavaScript; the risk is in viewers and in LibreOffice's PDF import. Reading PDF text with `pypdf`, `pdfplumber` or `pypdfium2` does not run scripts. Rendering for the user's browser should be treated as the user's PDF viewer's job.

## 3. Per-format comparison

Library versions, dates and licences below were read from PyPI/npm/GitHub at research time.

### 3.1 Read / extract

| Library | Version, last upload | Licence | Notes |
|---|---|---|---|
| openpyxl | 3.1.5, 2024-06 | MIT | Read/write xlsx/xlsm. No formula calculation. No `.xls`. Install `defusedxml`. Release cadence slow. |
| pandas | 3.1.1 | BSD-3 | Data analysis. 11 to 12 MB wheel. Already in image. |
| python-calamine | 0.9.1, 2026-11 | MIT | Rust reader for xlsx/xls/xlsb/ods; fast; **cached values only**; read-only. Wheel ~1 MB. Good for `.xls`, `.xlsb`, `.ods` without LibreOffice. |
| xlrd | 2.0.2, 2025-06 | BSD | `.xls` only (no xlsx since 2.0). Calamine supersedes it. |
| polars | 2.2.0 | MIT | Dataframes; not needed if pandas is present. |
| python-docx | 1.2.0, 2025-06 | MIT | Read/write docx; no tracked-changes or comments editing API; runs split. |
| mammoth | 1.13.0 | BSD-2 | docx to HTML/Markdown, semantic only; read-only. |
| python-pptx | 1.0.2, 2024-08 | MIT | Read/write pptx; cannot duplicate slides; no SVG/EMF read. |
| pypdf | 7.2.0, 2026-11 | BSD-3 | Text, metadata, merge/split/encrypt, forms. Frequent DoS advisories. Pure Python (0.4 MB). Already in image. |
| pdfplumber | 0.11.11 | MIT | Text with layout, tables; built on `pdfminer.six`. |
| pdfminer.six | 20260107 | MIT | Text layout engine under pdfplumber. |
| pypdfium2 | 5.15.2, 2026-11 | BSD-3 / Apache-2.0 (PDFium) | Render PDF pages to images and extract text; 3.6 to 4.5 MB wheel. Best permissive choice for page images. |
| PyMuPDF | 2.2, 2026-11 | **AGPL-3.0** (or commercial) | Fast and complete, 68 MB wheel. **Do not use.** |
| markitdown | 0.1.9, 2026-10 | MIT | One call to Markdown for docx/xlsx/pptx/pdf/images/html; good for LLM reading but loses cell coordinates (the Anthropic skill says not to plan edits from it). Pulls many optional extras; install with a narrow extra set. |
| docling | 2.154.0 | MIT | Layout-aware PDF/docx/pptx parsing with ML models; depends on `docling-slim[standard]`. Heavy; not for a small sandbox. I did not measure its install size. |
| unstructured | 0.27.38 | Apache-2.0 | Broad partitioner; dependency list includes `numba`, `spacy`, `numpy`, `nltk`-style NLP stacks. Heavy. Not recommended. |
| LibreOffice | 25.2 (measured) | MPL-2.0 | Reads everything including `.doc/.xls/.ppt/.odt/.ods/.odp` by conversion. |

### 3.2 Edit / create

| Library | Licence | Fit |
|---|---|---|
| openpyxl | MIT | Edit existing xlsx in place (formulas as strings, styles, charts, data validation). Drops shapes/slicers/text boxes on save. |
| XlsxWriter 3.3.4 (BSD-2) | BSD-2 | Create new workbooks only, richer charts and formatting than openpyxl, cannot read. Good for "create report" tasks. |
| python-docx | MIT | Create and edit paragraphs, tables, images, headers/footers. For tracked changes, comments or fragmented runs you must edit XML (Anthropic skill does this). |
| docxtpl 0.20.2 | **LGPL-2.1** | Jinja templating over python-docx. LGPL is acceptable only as an unmodified dependency; flag for owner. |
| docx (npm, docx-js) 9.16.1 | MIT | Create only. Needs Node in the image. Python-docx makes this unnecessary for Mokinjay. |
| python-pptx | MIT | Create decks, fill placeholders, add charts and tables. |
| pptxgenjs 4.0.1 | MIT | Better visual output for new decks than python-pptx; needs Node; has the file-corruption pitfalls listed in 2.1. |
| reportlab 5.1.2 | BSD | Create PDFs (canvas and Platypus). Best permissive generator. Core fonts have no sub/superscript glyphs. |
| fpdf2 2.9.0 | **LGPL-3.0** | Lighter PDF generator. Flag; reportlab is the permissive option. |
| pikepdf 10.18.2 | MPL-2.0 | qpdf bindings: rewrite, linearize, repair, merge. Compiled wheel 2.5 MB. MPL is file-level copyleft and fine as a dependency. |
| pypdf | BSD-3 | Merge, split, rotate, watermark, fill AcroForm fields. |
| pdf-lib 1.17.1 (npm) | MIT | JS only; last push 2024-07. Not needed if pypdf/pikepdf are present. |
| Pillow 13.0.0 | MIT-CMU | Image resize/convert/annotate; already needed for images. |
| ezodf 0.3.2 | MIT | ODF read/write; last release 2015. Not recommended. |
| odfpy 1.4.1 | Apache-2.0 / GPL (dual) | Last release 2020. Prefer converting ODF with LibreOffice or reading ODS with calamine. |
| LibreOffice (UNO or convert-to) | MPL-2.0 | Only practical way to create ODF and to convert between legacy and OOXML. |

### 3.3 Formula recalculation, rendering, conversion

| Tool | Licence | Job | Size / speed | Fidelity and coverage | Verdict |
|---|---|---|---|---|---|
| **LibreOffice headless** (Debian packages) | MPL-2.0 | recalc, render to PDF/PNG, doc/xls/ppt/odf to OOXML | +498 MB (measured); 0.4 to 0.8 s cold on small files; 190 to 230 MB RSS | Evaluates Excel 2007-era functions and, in 25.2, XLOOKUP/LET/TEXTJOIN/FILTER/UNIQUE (spill caveat). Layout differs from Word/PowerPoint by font substitution; use Carlito/Caladea/Liberation | **Use for the three jobs, confined.** |
| LibreOfficeKit (`lok`, Gotenberg; `@deepseek-ai/libreoffice-kit`) | MPL-2.0 | same engine, in-process API | same install | Used by Gotenberg and DeepSeek Harness to avoid soffice process start | Optional optimisation; not a smaller dependency. |
| unoserver / unoconvert | MIT | keeps LibreOffice warm | same install | Removes cold start; adds a long-lived listener | Defer; only if cold-start latency matters. |
| Collabora Online / CODE | MPL-2.0 core, server product | Same LibreOffice core as a web service | larger | Browser editing | Not a recalc tool; out of scope. |
| `python-calamine` | MIT | read cached values | 1 MB | No calculation | Reader, not a recalculator. |
| `formulas` 1.3.4 | EUPL-1.1+ | pure-Python recalc | 0.13 MB | Partial function set (not tested) | Copyleft; do not use. |
| `pycel` 1.0b30 | GPL-3.0 | recalc | small | Last release 2021 | Do not use. |
| `xlcalculator` 0.5.0 | MIT | recalc | small | Last release 2023; partial | Too stale to trust. |
| Gnumeric `ssconvert` | GPL (binary) | recalc and convert xlsx/xls/ods/csv | Smaller than LibreOffice (not measured) | Weaker formatting round-trip | Possible Calc-only fallback if image size becomes the problem; not measured. |
| ONLYOFFICE Document Builder / x2t | AGPL-3.0 | convert, recalc | large | Good OOXML fidelity | AGPL; do not use. |
| pandoc 3.x | GPL-2.0 | docx/odt/html/md conversions | ~100+ MB (not measured) | Reads docx to Markdown with tracked changes; no layout | GPL binary; calling it as a process is allowed but Mokinjay cannot copy its code. Not needed; `mammoth` and `markitdown` cover reading. |
| Apache POI / docx4j (JVM) | Apache-2.0 | formulas evaluator, docx manipulation | JRE adds ~100+ MB (not measured) | POI evaluates a subset of Excel functions | Adds a runtime for a partial engine; not worth it. |
| Aspose, Spire | Commercial | all | n/a | n/a | Licence fees; flag only. |
| Poppler (`pdftoppm`, `pdftotext`, `pdfimages`) | GPL-2/3 | render and extract | ~few MB | Good | GPL binary; `pypdfium2` is the permissive in-Python replacement. |
| qpdf | Apache-2.0 | repair, linearize, merge | small | Good | pikepdf covers it from Python. |

## 4. Conclusions

1. **Reading:** Mokinjay already reads docx/pptx/pdf/xlsx/text. The gaps are `.xls/.xlsb/.ods` (add `python-calamine`), page images for vision models (add `pypdfium2`), tables in PDFs (add `pdfplumber`), and legacy `.doc/.ppt` (LibreOffice conversion).
2. **Editing:** openpyxl, python-docx and python-pptx edit well when the agent is told their limits (shapes lost on save, runs fragmented, no tracked-changes API). The Anthropic skills handle the cases the libraries cannot (tracked changes, comments, slide duplication) with unpack/edit-XML/validate scripts. Mokinjay should prefer typed helper tools for those cases over free-form agent code.
3. **Creating:** python-docx, python-pptx, XlsxWriter/openpyxl and reportlab cover creation with permissive licences. Node libraries (docx-js, pptxgenjs) give nicer decks but bring a Node runtime and corruption pitfalls; they are not required.
4. **Recalculation is the only hard dependency on LibreOffice.** openpyxl and XlsxWriter write formulas without cached values, so any consumer that reads cached values (pandas, previewers, the web UI, the agent's own verification) sees empty cells until a real engine recalculates. This is the specific reason the Anthropic and DeepSeek skills both ship LibreOffice.
5. **Rendering** is the second reason: the agent can only check layout if it can look at it. `office_render`-style tooling (PDF then `pypdfium2` to PNG) gives that.
6. **Security posture:** LibreOffice is a large attack surface, but the existing sandbox model (hostile code, `--network none`, read-only root, non-root, memory/CPU caps, timeout) already assumes the container can be compromised. A document-triggered LibreOffice exploit gets the same privileges as the LLM-written code already running there, provided nothing sensitive is mounted. The worse design is the Harness one (LibreOffice in the host process). I did not review Mokinjay's `sandbox/` code; the claim "existing flags cover this" comes from the steering documents' description.
7. **The Anthropic skills' recalc approach (copy, temp profile, macro that calls `calculateAll`, write back only values) is the pattern to copy** because it never lets LibreOffice rewrite the user's file and it reports uncomputed formulas explicitly.

## 5. Recommended library set

| Format | Read | Edit | Create | Recalc / render / convert | Licences |
|---|---|---|---|---|---|
| XLSX / CSV | pandas, openpyxl, python-calamine (xls/xlsb/ods) | openpyxl | openpyxl or XlsxWriter | LibreOffice (recalc; xls/ods conversion) | MIT, BSD, MIT, BSD-2, MPL-2.0 |
| DOCX | python-docx, mammoth (HTML/Markdown view) | python-docx; XML edit with `defusedxml`/lxml helper for tracked changes and comments | python-docx | LibreOffice (render, `.doc` conversion) | MIT, BSD-2 |
| PPTX | python-pptx | python-pptx; XML helper for slide duplication | python-pptx | LibreOffice (render, `.ppt` conversion) | MIT |
| PDF | pypdf, pdfplumber (tables), pypdfium2 (text and page images) | pypdf, pikepdf | reportlab | pypdfium2 for render | BSD-3, MIT, BSD/Apache, MPL-2.0, BSD |
| Images | Pillow | Pillow | Pillow | none | MIT-CMU (set `MAX_IMAGE_PIXELS`, treat `DecompressionBombWarning` as error) |
| ODF, `.doc`, `.xls`, `.ppt` | python-calamine for `.xls/.ods`; LibreOffice convert for the rest | convert to OOXML first, then edit | LibreOffice convert from OOXML | LibreOffice | MIT, MPL-2.0 |
| Safety | defusedxml (PSF), lxml (BSD-3) | | | | |

Excluded: PyMuPDF (AGPL), pycel (GPL), formulas (EUPL), ONLYOFFICE (AGPL), Aspose/Spire (commercial). Flagged but permitted only with owner approval: docxtpl (LGPL-2.1), fpdf2 (LGPL-3.0), odfpy (Apache/GPL dual, 2020), pandoc and Poppler (GPL binaries).

Pin exact versions in `backend/requirements.txt` for backend-side libraries; the sandbox Dockerfile currently pins by image tag (comment in `docker/Dockerfile.sandbox`), which should stay the model.

Estimated sandbox image impact (pip wheel sizes from PyPI; LibreOffice measured):

| Addition | Size |
|---|---|
| python-pptx 0.5 MB + lxml 4 to 6 MB + XlsxWriter 0.2 MB + python-calamine ~1 MB + pdfplumber/pdfminer.six ~7 MB + pypdfium2 4 to 5 MB + reportlab 2 MB + pikepdf 2.5 MB + Pillow 5.5 to 7 MB + mammoth 0.1 MB + defusedxml | ~30 MB |
| `markitdown` with narrow extras (docx, xlsx, pptx, pdf) | adds little beyond the above (0.09 MB wheel, plus `magika`, which I did not measure) |
| LibreOffice Calc+Writer+Impress + 2 font packages | +498 MB measured |
| Total target | ~408 MB now, ~440 MB without LibreOffice, ~940 MB with it |

## 6. Verdict on LibreOffice and how to confine it

**Needed:** yes, for (1) formula recalculation after edits, (2) PDF/PNG rendering for visual checking and for the user's preview, (3) conversion of `.doc/.xls/.ppt/.odt/.ods/.odp` to OOXML. **Not needed:** for reading or writing modern OOXML, PDF text, CSV, images. If the owner defers recalc and rendering, LibreOffice can be omitted and the image stays ~440 MB.

**Best alternative per job:**

| Job | Best alternative | Why it is not enough |
|---|---|---|
| Recalculate | none permissive and complete | `xlcalculator` stale; `formulas` EUPL; `pycel` GPL; POI partial and JVM |
| Render | `pypdfium2` for PDFs only | Office files still need LibreOffice to become PDF |
| Legacy convert | `python-calamine` for `.xls/.xlsb/.ods` reads | No legacy `.doc/.ppt` reader in permissive Python |
| Read for LLM | `markitdown`, `mammoth`, `python-pptx` | Does not recalc or render |

**Confinement checklist** (from Anthropic's `soffice.py`/`recalc.py`, Stirling PR #8150, Dangerzone, Gotenberg, and the advisory list):

1. `--network none` (already in force). Observed: with network available, an HTML file with a remote image made conversion wait ~10 s; Stirling had an SSRF advisory for the same input.
2. Fresh throwaway user profile per job (`-env:UserInstallation=file:///tmp/...` in tmpfs), never a shared or persistent profile. Required anyway because root is read-only and the user is non-root.
3. Macros disabled and never run: use only `--convert-to` or one fixed Basic macro of ours; never open a document with macro execution enabled. I did not verify the exact registry keys in the 25.2 profile in this run (the `MacroSecurityLevel` grep printed nothing). The implementation step must set and test them.
4. Strip non-internal relationships in OOXML packages before rendering (copy Anthropic's approach), and refuse to convert `.xlsm`, encrypted, or very large packages.
5. Work on a copy; never let LibreOffice overwrite the original upload; write back only recomputed values for recalc.
6. Hard wall-clock timeout (`timeout`) and memory cap. Budget at least 512 MB for a LibreOffice job (230 MB measured on trivial input); the current "small memory" sandbox needs a separate budget line in `sandbox/budget`.
7. Zip and XML limits before invoking LibreOffice or Python parsers: total uncompressed size, member count, compression ratio, per-part size; `defusedxml` for any XML we parse ourselves.
8. Scrub the environment to an allowlist (Stirling) and keep no secrets in the container; LibreOffice has had env/INI exfiltration advisories.
9. One LibreOffice process per job (no warm shared daemon) until a measured latency need exists; if unoserver is later added, bind it to a UNIX pipe inside the container only.
10. Pin the LibreOffice package/version in the sandbox image, rebuild on a schedule, and record the version in the image tag. 25.2.3 is behind the 26.2.x fixes noted above.
11. Optional hardening if the owner wants more depth: seccomp profile similar to Stirling's (AF_UNIX only, deny ptrace, `process_vm_*`, `io_uring`), `no-new-privileges`, and gVisor (`runsc`) as in Dangerzone.

**Where to run it.** Two designs, my recommendation is A:

- **A. Separate image variant** (`mokinjay-sandbox-office:N`, same flags and same kernel/protocol), selected only for runs whose agent has files attached or office tools enabled. Keeps the default image small and fast; LibreOffice never runs in the host backend process.
- **B. One bigger image.** Simpler, but every run pays ~500 MB of extra pull/storage, and LibreOffice is present in contexts that never need it.

## 7. Edge cases and pitfalls the file tools should encode

- Read-before-write and verify-after-write: reopen the saved file and compare sheet names, formulas, styles and totals (DeepSeek skill).
- Never save over the uploaded original; save a new file and only then swap (both vendors).
- Detect real type by content (zip signature, `magika` or `filetype`), not by extension; do not rename `.xls/.xlsb/.xlsm/encrypted` to `.xlsx`.
- Recalculate after any formula write; list uncomputed formulas; do not replace formulas with constants.
- `data_only=True` plus save destroys formulas; two loads are required to see formulas and values.
- Warn when openpyxl will drop shapes, slicers, text boxes, VBA, charts it cannot round-trip.
- Neutralise user-supplied strings that start with `=`, `+`, `-`, `@`, tab or CR when writing cells that other people will open; keep real formulas explicit through a separate argument.
- Escape `&` in values written into raw XML; preserve `xml:space="preserve"` for leading and trailing spaces.
- Render and look when appearance matters; a blank render means the renderer failed.
- Output store with retention, byte caps and per-session ownership (DeepSeek `office-kit` design) maps onto the owner's 30-day object-storage retention idea.

## 8. Open choices for the owner

1. Include LibreOffice now (recalc, render, legacy conversion) or defer and ship the Python-only set first (~440 MB)?
2. Separate office image variant (A) or single bigger image (B)?
3. Calc-only LibreOffice (smaller, no docx/pptx rendering) or Calc+Writer+Impress? I measured only the three-app set.
4. Accept LGPL dependencies (`docxtpl`, `fpdf2`) or stay strictly permissive (MIT/BSD/Apache/MPL)? My recommendation: skip both.
5. Add Node libraries (docx-js, pptxgenjs) for nicer new decks, or stay Python-only with python-pptx?
6. How current must LibreOffice be: Debian trixie's 25.2.x (verify Debian security backports) or a newer 26.2.x build from upstream or backports?
7. Keep one process per job (simplest, ~0.4 to 0.8 s) or add a warm unoserver pool later?
8. Macro-enabled files (`.xlsm`, `.docm`): refuse, or convert-only without running macros?
9. Typed helper tools for the awkward cases (tracked changes, comments, slide duplication, recalc, render, convert) versus leaving them to agent-written code; the Anthropic skills use scripts for these, DeepSeek uses typed tools.

## 9. Limits of this research

- I read the four Anthropic SKILL.md files, `soffice.py` and the first part of `recalc.py`; I did not read `validate.py`, the XSD set or the pdf scripts line by line.
- I did not review Mokinjay's `sandbox/` code. Statements about its flags come from the steering rules and `docker/Dockerfile.sandbox`.
- Debian security-backport status for 25.2.3, macro-security registry keys in the headless profile, ssconvert/pandoc/POI/docling sizes, python-docx/pptx entity-resolution settings, and wide-file performance were not measured.
- Image sizes come from one run on one machine with `--network host` (Docker bridge networking failed on this host).
