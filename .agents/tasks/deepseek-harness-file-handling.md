# deepseek-harness: file toolset and document handling (read-only investigation)

Repo: `/home/imyuvi/projects/deepseek-harness` (HEAD ca33fd6843, version 0.2.2-rc.4). Nothing in it was modified and no code was copied. Paths below are relative to that repo. Quotes are 25 words or fewer.

**Licence.** Repo is MIT, "Copyright (c) 2026 DeepSeek" (`LICENSE`). Ideas can be reused. Bundled third-party pieces carry their own licences (`THIRD_PARTY_NOTICES.md`). The LibreOffice kit `@deepseek-ai/libreoffice-kit` is MPL-2.0 (line 40, section at line 203).

## 1. Summary answer

- The harness ("dsh") is a TypeScript/Node monorepo (pnpm workspaces, Node >= 24.9, root `package.json`). It sits on a "cordis" plugin/service container. Python is only a sidecar SDK plus a bundled interpreter for model-written scripts. Tools are plugins that register with `ctx.tools.register(defineTool({...}))` and add system-prompt sections with `ctx.systemPrompt.section(...)`.
- **Text files** get four dedicated tools plus search: `read`, `write`, `edit`, `apply_patch`, `read_image`, `glob`, `grep`. Editing is literal-string and UTF-8 only. A binary file (NUL byte) or invalid UTF-8 is rejected, so none of these tools touch DOCX, PPTX, PDF or XLSX bytes.
- **Office and PDF files** are handled in two ways:
  - The model writes Python with `python-docx`, `python-pptx`, `openpyxl` and `pandas`. A bundled interpreter provides them, and skills tell the model how.
  - Three on-demand host tools (`office_render`, `office_convert`, `office_recalculate`) run LibreOffice Kit inside the host process. They render pages to images, convert formats and recalculate formulas.
- There is **no PDF text-extraction tool** and no OCR. I found no use of pypdf, pdfplumber, PyMuPDF, markitdown, pandoc or tesseract in skills, tools or notes. PDFs reach the model only as rendered page images, or as a converted file to hand to the user. For PDF output, the Office skills tell the model to convert with `office_convert format:"pdf"`.
- The read-before-write and stale-version guard is **implemented but disabled by default** in the shipped bundle (`disabled: true`, see 2.3). That is a deliberate maintainer decision based on benchmarks.
- The sandbox confines **file writes only**. The repo's own docs say it has no network, CPU or memory policy.

## 2. Architecture, tools, guards

### 2.1 Definition, dispatch, prompting
- Tools: `defineTool({name, description, parameters, output:{schema, render, presentationMeta}, execute})`. See `packages/fs/tool-fs/src/read.ts` ~line 76 and `edit.ts`, `write.ts`.
- Per-tool prompt sections are rendered only while the tool is visible to that agent: `ctx.tools.get('read', scope) === undefined ? '' : ...` (`read.ts` ~line 73, `write.ts`, `edit.ts`).
- Guidance text (verbatim, short):
  - read: "Use the read tool — not shell commands like cat, sed, head, or tail — to inspect text files."
  - write: "Read an existing file before overwriting it with write and prefer edit for targeted changes."
  - edit: "Read a file before editing it unless you just created or edited it in this session."
- Tool descriptions: `read` = "Read a UTF-8 text file and return line-numbered content."; `write` = "Create or fully replace a UTF-8 text file."; `edit` = "Edit an existing UTF-8 text file by replacing literal text."
- The write/edit schemas ask the model to emit `file_path` before the content. This only guides streaming; JSON order is not enforced (`packages/fs/tool-fs/README.md`).
- Generated schemas for every tool are in `docs/tool-catalog.md`.
- Errors carry stable codes plus a recovery sentence that tells the model what to do next. Examples: `cannot modify "<path>": file has not been read — read the file, then retry`. Code: `packages/fs/tool-fs/src/error.ts` and the README "Failures and recovery".

### 2.2 Tools: names, parameters, caps
Source: `packages/fs/tool-fs/README.md` (tools table, config table), `docs/tool-catalog.md`.

| Tool | Parameters | Notes |
|---|---|---|
| `read` | `file_path`, `offset?` (1-based), `limit?` | Line-numbered output with a pagination footer. Caps: `readLimit` 2000 lines, `readMaxLineLength` 2000 chars, `readMaxBytes` 51200 B per call. Files >= `readStreamMinSize` 10 MiB (or unknown size) are streamed. |
| `read_image` | `file_path` | PNG/JPEG/WebP/GIF. Registered only when an attachment store exists. Refuses a model that does not declare image input (`MODEL_DOES_NOT_SUPPORT_IMAGES`). Auto-downscales, and its description says "do not install image libraries or create thumbnails". |
| `write` | `file_path`, `content` | Create or atomically replace a whole file. |
| `edit` | `file_path`, `old_string`, `new_string`, `replace_all?` | Literal replacement. |
| `apply_patch` | `input` | Codex-style `*** Begin Patch` grammar: add, update, delete, move. Whole-patch preflight, then sequential commit. Shipped on by default in `dsh-base`. |
| `str_replace_editor` | `command`: view, create, str_replace, insert | Alternative Claude-style editor. Not in default bundles ("intended for custom compositions"). |
| `glob` | `pattern`, `path?` | ripgrep-based. Finds files, not directories, including hidden and ignored files. Mtime order. 100 paths inline, then sampled, with the full list spilled to a file. |
| `grep` | `pattern`, `path?`, `include?` | ripgrep regex. 250 matches. Rejects negated or comma-list `include` globs (`grep.ts` ~lines 63-75). The pattern is passed as `--regexp=` and the path after `--`, so it cannot be read as a flag. |

Both search tools use the packaged ripgrep (`@vscode/ripgrep`) through `ctx.subprocess`, with no shell layer. There is no separate "list directory" tool. `str_replace_editor view` lists directories two levels deep.

### 2.3 Guard logic
- **Read-before-write and stale detection.** `packages/fs/fs-observation-policy/src/index.ts`:
  - It keeps a WeakMap per session (the "owner") of target key to observation (`present` + version, or `absent`).
  - `writeIntent`: a previously read file gives `replaceIfVersion(version)`. An unseen or absent file gives `createIfAbsent`.
  - `editIntent` and `deleteIntent` (`requirePresent`) throw `FS_NOT_OBSERVED` ("edit requires reading ... first") for an unseen file. They throw `FS_NOT_FOUND` for a file observed absent.
  - `read` emits `fs/observed` after success. Successful write and edit also record the new version.
  - Observations are not persisted. A resumed session must re-read.
  - A call with no agent session cannot satisfy the guard.
- **Version token** (`packages/fs/fs-local/src/fsio.ts` ~line 77): `dev:ino:size:mtimeNs:ctimeNs`. It is metadata only, with no content hash.
- **Check under a per-target lock** (`fs-local/src/index.ts` ~lines 254-275 and 350-375). A mismatch gives `FS_STALE_VERSION` ("file changed since it was read"). Overwriting an existing file with no intent gives `FS_NOT_OBSERVED`. The stale check runs before the match check, so the model gets `FS_STALE_VERSION` and not a misleading no-match error.
- **Shipped default is OFF.** The `dsh-base` row ships `disabled: true`, "A model can overwrite or edit a file it never read". Reason given: benchmark comparison between maintainers. The guard is restored with `disabled: false`. Without the policy, tools are atomic but unconditional.
- **Match rules** (`fs-local/src/fsio.ts` `applyLiteralEdit`, ~lines 836-870):
  - Literal match only, no fuzzy matching.
  - CRLF is normalized to LF in `old_string`, `new_string` and the file. The file's original line-ending style is detected from the first 4096 chars and restored on write.
  - Zero matches gives `FS_EDIT_NOT_FOUND`. More than one match without `replace_all` gives `FS_AMBIGUOUS_EDIT` ("provide a more specific old_string or set replace_all to true").
  - `edit` also rejects an empty `old_string` and `old_string === new_string` (`edit.ts` `parseEditArgs`).
  - `apply_patch` uses staged matching (`packages/fs/fs-patch/src/apply.ts`, whitespace-trim passes), then `FS_PATCH_MISMATCH`.
- **Encoding.** Strict UTF-8: `TextDecoder('utf-8', {fatal:true})`. A NUL byte in the first sample or anywhere (edit) gives `FS_NOT_TEXT` "binary file" / "invalid UTF-8 text" (`fsio.ts` ~lines 346-406, 768). There is no BOM or other-charset handling. I found no other charset support.
- **Atomic write** (`fsio.ts` ~lines 590-680): staging dir `0o700`, temp file opened with `wx` and `0o600`, then `rename`. The original mode is restored. Writes through a symlink update the target.
- **Path confinement.**
  - `fs-local` has none. `resolveLocalTarget` resolves relative paths against the session cwd, expands `~`, and realpaths the nearest existing ancestor. Absolute paths and `..` are allowed.
  - `fs-sandbox` (optional backend) confines only mutations, by mode: `read-only` rejects all, `workspace-write` allows the workspace plus temp roots, `danger-full-access` allows everything. The fence covers write, edit, patch, delete and move. A move checks both ends. A denial returns `FS_SANDBOX_DENIED` with an escalation hint (`sandbox_permissions`, `justification` fields, approval flow). Reads stay unconfined.
- **Size caps.** Read caps are above. Overwrite diffs are limited to 10 MiB per side (`diffBasisMaxBytes`). I did not find a max file size cap on `write` or `edit`.
- **Undo.** I found no undo tool for the model. The `write`/`edit` results carry `before`/`after` text in the tool result and `meta.diffs` for UI diff cards (`edit.ts` `presentationMeta`, `diff.ts`). The notes mention a UI "Review" capture, which I did not trace.
- **Diff.** Hunk diffs are computed on LF-normalized basis text. `apply_patch` records per-operation status (`completed`/`failed`/`unknown`/`skipped`) and treats `FS_IO_ERROR` and `FS_ABORTED` as "unknown" when the file version changed.

## 3. DOCX, PPTX, PDF, XLSX, CSV, images

| Format | Read | Edit | Create | Validate / render |
|---|---|---|---|---|
| DOCX | Model-written Python with `python-docx` 1.2.0 | `python-docx`, "Update the relevant runs; assigning paragraph `.text` destroys run formatting" | `python-docx` | Reopen with `python-docx`. `office_render` only when styling or layout is the request. |
| PPTX | `python-pptx` 1.0.2 | `python-pptx`, preserving mixed text formatting | `python-pptx` (native charts, local images only) | Reopen. `office_render` once after any visible change. |
| XLSX | `openpyxl` 3.1.5 (`data_only=False` to keep formulas), `pandas` 3.0.1 for analysis | `openpyxl` only. A DataFrame round trip can lose formulas, charts and formatting. | `openpyxl` (`XlsxWriter` 3.2.9 is bundled for new files) | Reopen with both `data_only` modes. `office_recalculate` for cached values. |
| CSV | No dedicated tool. `read` works (it is UTF-8 text). `pandas` for analysis. | Text tools, or `pandas` | via `office_convert format:"csv"` (needs `sheet` for multi-sheet books) | No CSV-specific rule found. |
| PDF | No text extraction. `office_render` returns page images (`pdf` is an accepted input). | None | `office_convert` to `pdf` only from Office inputs. Not for PDF inputs. | Check the copy is nonempty and starts with `%PDF-` (office skill). |
| Legacy doc/xls/ppt | Not readable by the Python libraries | `office_convert` to docx/xlsx/pptx, copy it, edit the copy | n/a | n/a |
| Images | `read_image` (PNG/JPEG/WebP/GIF) | none | none | Downscaling is automatic. Pillow 12.3.0 is in the bundle. |

Evidence:
- Skills: `packages/skill/skill-office/assets/{office,office-docx,office-pptx,office-xlsx}/SKILL.md`. They are loaded on demand via a `skill` tool, so their text costs tokens only when the model loads them.
- Bundled Python packages: `THIRD_PARTY_NOTICES.md` lines ~309-321 (`lxml`, `numpy`, `openpyxl`, `pandas`, `pillow`, `python-docx`, `python-pptx`, `xlsxwriter`...). They come from a hash-locked wheel set (`scripts/primary-runtime/lock.json`).
- Interpreter: `load_workspace_dependencies` tool (`packages/skill/tool-workspace-dependencies`) returns absolute paths to the bundled Python. The skill text says "Do not install packages or search for a system Python for the default workflow."
- `packages/skill/skill-office/src/index.ts` appends a "Python environment" section to the three format skills. A `pythonEnvironment: 'user'` mode points at the user's own Python instead.
- Model-facing rules in the skills worth noting:
  - Name scripts so they do not shadow library modules (`inspect.py`, `docx.py`, `zipfile.py`).
  - Do not unzip DOCX or dump XML for ordinary text edits.
  - Save to a new file unless an in-place edit is requested.
  - Never replace formulas with constants.
  - Do not rename `.xls`/`.xlsb`/encrypted/macro files to `.xlsx`.
  - Do not represent ordinary replacement as tracked changes.
  - If a render comes back fully blank, stop visual checks and state a fixed sentence: "Content and structure checks passed; visual inspection was not completed."
  - Final delivery is by `present({"files":[{"path":...}]})`.
- Office tools: `packages/document/tool-office` (schemas in `docs/tool-catalog.md` lines ~697-812):
  - `office_render(input, pages?, sheet?, range?, dpi 24-600, default 144)`: PNG images in the tool result. Needs an image-capable model route, otherwise `MODEL_DOES_NOT_SUPPORT_IMAGES`. Limits: `maxImages` 20, `maxImagePixels` 8,388,608, `maxImageDimension` 8192, `maxImageBytes` 32 MiB per render. An oversized selection fails and is not truncated.
  - `office_convert(input, format, sheet?)`: Word to pdf/docx/odt/txt, Excel to pdf/xlsx/ods/csv, PowerPoint to pdf/pptx/odp. `docx → txt` is the only built-in way to get plain text out of a Word file without Python.
  - `office_recalculate(input, format: xlsx|ods)`.
  - Tools are activated only after an Office skill loads (appear on the next step; calling earlier gives `UNKNOWN_TOOL`).
- Office kit (`packages/document/office-kit/README.md`):
  - It runs LibreOffice Kit, native engine where a package is declared, else a Node WASM build, **inside the host process**.
  - Limits: `maxConcurrentConversions` 2, `timeoutMs` 60 s, `maxInputBytes` 50 MiB, `maxOutputBytes` 100 MiB, `maxOutputStoreBytes` 512 MiB, `outputRetentionMs` 24 h, 8 outputs and 128 MiB cache, a bounded queue (32 readers, 8 queued jobs), foreground priority over background previews.
  - Results are cached by SHA-256 of the source bytes. A changed source version rejects the operation (`OFFICE_SOURCE_CHANGED`). Missing fonts are reported to the model.
  - Typed error codes: `OFFICE_BUSY`, `_TIMEOUT`, `_INPUT_TOO_LARGE`, `_OUTPUT_TOO_LARGE`, `_INVALID_DOCUMENT`, `_CONVERSION_FAILED`, and others. Every `unavailable` failure tells the model not to substitute system soffice or npx.
- Design rationale (`.agents/notes/implemented/architecture/2026-10-31-native-office-tool.md`): the earlier design ran the LibreOffice CLI through the shell, and sandbox restrictions made the same render pass or fail depending on the deployment. Rendering PNG files and re-reading them with `read_image` was also removed because it cost extra calls and cleanup. Images are now returned directly and persisted via the attachment store.
- Browser preview is a separate client package (`packages/client/ui-sidebar-documentpreview`, uses `pdfjs-dist` Apache-2.0, plus an Excel preview). It is not part of the agent's file tools. The Office kit exposes an `officeKit.render` Remote method that returns PDF bytes for it. I did not read the preview code in depth.

## 4. Sandbox, limits, outputs

- **Shell sandbox** (`packages/sandbox/sandbox-local`): on Linux it runs `bwrap` (read-only host root, fresh `/dev`, private PID namespace, ephemeral `/tmp`, writable binds for the workspace) and falls back to Landlock. macOS uses Seatbelt and Windows uses an ACL restricted token. `SANDBOX_UNAVAILABLE` is raised and the command is never run unconfined. Enforcement is reported as `full` or `partial`.
- **Policy vocabulary is file effects only.** `packages/sandbox/sandbox/README.md:166`: "the seam expresses no network, process, syscall, device, or credential restrictions". `sandbox-policy/README.md:162` says the same. The README for the Windows backend says a confined child can "open sockets". So the harness has **no network isolation, memory cap or CPU cap** of its own. It says to use "a container or remote executor" for that (sandbox-local README). Default mode is `read-only` and a deployment opts into `workspace-write`.
- **Python run by the model** goes through the `bash` tool: fresh shell per call, `timeoutMs` param (executor default and cap), on expiry the command moves to a background job instead of being killed, output truncated to its tail with the full output spilled to a file (`docs/tool-catalog.md` ~line 655, `packages/shell/tool-bash/README.md`).
- **Office kit runs outside the shell sandbox.** It is in the host process, so the bwrap rules do not apply to it, and the native parser handles untrusted documents with the host user's permissions. This is listed as a known limitation in the `tool-office` README.
- **Output collection.**
  - Files the model's scripts create are ordinary workspace files. The model announces them with `present` (`packages/deliverables/tool-present`), which "records paths and optional descriptions without copying file contents". The user opens the live file. No upload or object store is involved.
  - Office kit outputs (`office_convert`/`office_recalculate`) are never written into the workspace. They go to a private store under `$DSH_HOME/office-kit/outputs`, grouped per root session. The model must copy the file with the shell. The tool says so: "Copy this temporary file to its destination with the shell now". The store entry is deleted after 24 h, when space is needed, or when the session ends.
  - Reason given in the design note: the filesystem service creates no binary files, and shell approvals already govern workspace writes. Consequence: no shell means no delivery of converted files.

## 5. Strengths, weaknesses, gaps

**Strengths**
- Small, uniform tool surface. Each failure carries a stable code plus a "do this next" sentence. That reduces model flailing.
- Version-based stale detection under a per-target lock, with read-first enforced as event-gate policy, not copy-pasted into each tool.
- Atomic write via temp file and rename, line-ending preservation, strict UTF-8, and a typed distinction between "not found", "ambiguous" and "stale".
- Format skills are short, prescriptive, and loaded on demand. Rules like "reopen and verify, do not dump XML" and "do not replace formulas with constants" target real failure modes. Tools that cost tokens (`office_*`) appear only after a skill loads.
- Render-to-image check for visual edits, with limits on image count, pixels and bytes.
- Dedicated recalculation step: openpyxl does not evaluate formulas, and the skill explains why.

**Weaknesses and gaps (my reading of the code and docs)**
1. Read-before-write is off in the shipped config. The owner's requirement (mandatory guard) would be the opposite of the shipped default.
2. The version is metadata-only (`dev:ino:size:mtimeNs:ctimeNs`). A same-size rewrite inside the filesystem's timestamp granularity could slip through. In a container with bind mounts or object-store sync, `ino`/`dev` may be unstable. I did not test this.
3. No format-aware tools for DOCX, PPTX, XLSX. Editing quality depends on the model writing correct python-docx/openpyxl code. The skills mitigate this with instructions and a post-save reopen check, but nothing forces the check.
4. No PDF text extraction and no OCR. A text PDF can only be seen as page images, which costs image tokens and requires an image-capable model.
5. `read` on any of these formats fails as "binary file" with no hint to use the Office skill. I saw no routing message in the `FS_NOT_TEXT` path (`fsio.ts:400`). The routing happens only through the `skill` descriptions ("Create or edit Office files; inspect Office files and PDFs").
6. `office_render` images are not shown in the web UI (documented limitation). The user does not see what the model checked.
7. Delivery of converted files needs a shell copy, and the Office kit store entry expires after 24 h. The `present` tool exposes a live path and does not preserve bytes, so it is not a durable download.
8. Office kit parsing happens in the host process, outside the shell sandbox (documented). For Mokinjay this would not carry over directly.
9. No network, CPU or memory limits in the harness sandbox (documented).
10. CSV has no encoding handling (UTF-8 only, no BOM or charset detection) and no skill of its own.
11. `office_convert` to `txt` and `csv` are the only text-extraction paths for Word and Excel. Nothing for PPTX text except Python.
12. I did not find an undo tool, only `before`/`after` in results for UI diffs.

## 6. What fits Mokinjay

Mokinjay: Python/LangChain, Docker sandbox with no network, files in `/data`, output to object storage.

- **Adopt (small, high value):**
  - Event-gate read-before-write design: per-run observation map, `FS_NOT_OBSERVED` / `FS_STALE_VERSION` errors with a recovery sentence. Make it mandatory, not default-off.
  - Version = stat metadata, but consider adding a content hash for small files, since containers can make inode and mtime less reliable.
  - Edit semantics: literal match, unique unless `replace_all`, CRLF normalization and restoration, atomic temp+rename, strict UTF-8 with a NUL check, a stale check before the match check. Read caps (2000 lines / 2000 chars / 50 KiB) are a reasonable starting point.
  - Error taxonomy with stable codes and a next-step sentence in each message.
  - Short per-tool prompt sections that appear only when the tool is attached.
- **Adopt for documents:**
  - The same Python library set (python-docx, python-pptx, openpyxl, pandas, Pillow, lxml, XlsxWriter) and the skill rules above. They can be pre-installed in the sandbox image, which fits "no network inside the sandbox" better than the harness's host-side approach.
  - Instead of letting the model write raw scripts, Mokinjay can wrap these libraries in tools (the owner's stated goal). The harness does not do this and relies on skill text. That is the main gap Mokinjay can fill.
  - A `render`, `convert` and `recalculate` trio is a good model. In Mokinjay these would call `soffice --headless` inside the container (the harness uses a LibreOffice Kit library in-process, which is a different, MPL-licensed integration). The tools would need a timeout, a concurrency cap and a size cap like the harness's (60 s, 2 conversions, 50 MiB in, 100 MiB out).
  - Guidance to copy: reopen and verify after save, never replace formulas with constants, do not unzip or dump XML for ordinary edits, name scripts so they cannot shadow libraries, save to a new file by default.
- **Do not copy as is:**
  - Host-process LibreOffice (no isolation).
  - Delivery by `present` of a live path (Mokinjay needs durable object storage with a 30-day expiry).
  - The shell-copy step for converted files (Mokinjay's sandbox tools can write straight to the output directory).
- **Gaps Mokinjay should fill itself:** PDF text extraction (the harness has none; candidates such as pypdf or pdfplumber were not researched here), OCR if needed, a CSV encoding rule, and a read-routing hint when a binary file is opened with the text tool.

## Open questions for the owner

1. Should the mandatory read-before-write guard cover only text and the new structured tools, or also files the model's own scripts write through the shell? The harness guard does not see shell writes at all.
2. Should structured edit tools for DOCX/PPTX/XLSX exist (cell/paragraph/slide operations), or should the model write Python with the guard applied only at save/commit? The harness chose the second.
3. For PDF: text extraction only, or also OCR and page-image rendering for image-capable models? The harness offers only rendered images.
4. Is LibreOffice (about 500 MB-1 GB installed, not measured here) acceptable in the sandbox image, and what timeout, memory and concurrency limits do you want for conversion?
5. Which container resource limits (memory, CPU, PIDs) apply to the sandbox? The harness gives no model for these.
6. Should a stale check use mtime/size metadata only, or also a content hash?
7. Does the user need to see what the model rendered (the harness web UI does not show it)?
