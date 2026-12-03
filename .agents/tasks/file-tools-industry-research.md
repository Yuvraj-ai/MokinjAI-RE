# Industry research: built-in file tools and guardrails for LLM agents

Scope: read-only research for Mokinjay's mandatory file-tool set. Nothing in the repo was edited except this report.
Source tags: **[V]** = fetched and read this session (primary doc or repo). **[S]** = search snippet only. **[K]** = from my background knowledge, not re-verified this session; treat as unverified.

---

## 1. Summary answer

**What the industry converges on.** Every serious agent harness gives the model a small, fixed set of typed file tools instead of letting it improvise with `cat`, `sed` and ad-hoc Python. The set is almost always:

| Role | Typical tool | Mutating? |
|---|---|---|
| Find files by name | `glob` / `find_file` / `ls` | no |
| Find content | `grep` / `search_dir` | no |
| Read | `read` / `view` / `read_file` (line-numbered, paged with offset/limit) | no |
| Surgical edit | `edit` / `str_replace` / `replace` (exact string, must be unique) | yes |
| Whole-file create | `write` / `create` | yes |
| Multi-file or diff edit | `apply_patch` / `patch` (model-specific) | yes |
| Escape hatch | `bash` / `execute` / `code_execution` (sandboxed) | yes |

**Guardrails that recur across systems** (each is a cheap check done by the tool, not by the model):

1. Exact-match, unique-match replace. Zero matches and multiple matches are both errors with a message that tells the model how to recover.
2. Read-before-edit, enforced by the tool (Claude Code) or by tool-description instructions (OpenHands, Anthropic text editor tool).
3. Paged reads with hard caps (lines, bytes, tokens, characters per line). Truncation is announced in the result, with the exact next `offset`.
4. Path confinement: canonicalise, reject `..`, absolute paths outside the root, symlinks, and hard-link surprises.
5. Binary and encoding refusal: refuse to text-edit anything that is not valid UTF-8 (Claude Code), fail on other binaries (OpenCode).
6. Syntax gate on edit: SWE-agent refuses an edit that introduces a lint/syntax error and shows before/after.
7. Dry-run, diff preview, backup or undo (MCP filesystem `dryRun`, OpenHands `undo_edit`, Anthropic's "back up before edit" guidance, OpenAI "backups and atomicity" guidance).
8. Errors returned as tool results (not exceptions), so the model can retry.
9. Permission model on the mutating tools only; read tools are free.

**What the other file types need.** No major vendor gives the model a bespoke DOCX/XLSX/PPTX editing *tool*. They give a sandboxed Python environment with openpyxl, python-docx, python-pptx, pypdf, pdfplumber, pillow preinstalled, plus **instructions** (Anthropic's open-source `docx`, `xlsx`, `pptx`, `pdf` Agent Skills) that say which library to use and which round-trip pitfalls to avoid. The guardrail is mostly the prompt plus a validation script (e.g. LibreOffice recalculation for XLSX).

**Recommendation for Mokinjay (details in section 7).** Add a mandatory host-defined set of 8 tools in v1: `inspect_file`, `list_files`, `find_files`, `grep_files`, `read_file` (dispatches by file type), `edit_file`, `write_file`, `diff_file`. Typed `edit_table`/`edit_document` for XLSX/DOCX/PPTX come later (table in 7.4, row 8). Keep `execute_python` as the escape hatch. The core design choice: because inputs are mounted **read-only** at `/app/data` and outputs go to `/app/output`, editing must be **copy-on-write into the output area**, with a per-run ledger that enforces read-before-write and stale-write detection by SHA-256. Also, the Docker flags have real gaps (no `--cap-drop`, no `no-new-privileges`, no `--pids-limit`, no seccomp/gVisor, no ulimits) and the sandbox image lacks `python-pptx`, `pdfplumber`, `defusedxml`, `Pillow`; see section 6.

---

## 2. Current Mokinjay state (what the tools must fit into)

Read from the repo; these facts constrain the design.

- `backend/app/services/agent_tools.py:95` `sandbox_python_tool(session, filenames)`: the only file-related tool. One free-form parameter `code: str`. Description tells the model: inputs read-only in `/app/data`, `/app/work` scratch, `/app/output` captured by name; pandas, openpyxl, python-docx, pypdf installed; 30 s timeout; "Print summaries, not whole files". Output is truncated via `_truncate`. Returns `files` as names only.
- `backend/app/services/sandbox/kernel.py` `Context` (lines ~56-118): `list_inputs`, `input_path`, `read_input`, `write_output`, `work_file`, `log`. `_inside()` does `realpath` + prefix check, rejects absolute paths and `..`. No `ctx.http`/`ctx.database` by design.
- `backend/app/services/sandbox/docker_backend.py:_run_command` (lines ~197-220) flags: `--memory`, `--memory-swap` (= memory), `--cpus`, `--network none`, `--user 1000:1000`, tmpfs `/app/work` and `/app/output` (64 MB each, `mode=1777`), data dir mounted `:ro`, IPC dir `:rw`, `--read-only`, `sleep <max_run>` with `--rm`.
- `backends.py` `ContainerSpec` defaults: 256 m memory, 0.5 CPU, `network="none"`, `read_only=True`, `max_run_seconds=1800`.
- `session.py:GeneratedFile` doc: a job can put up to the output tmpfs (64 MB) into the caller's memory. `_collect_outputs` returns `(name, size, data)`.
- `execute_tool` / `ToolSource` (`sandbox/tools.py`) already exist: a way to run **named, host-supplied source** in the kernel namespace. That is the natural mounting point for trusted file-tool code (see section 7).
- `docker/Dockerfile.sandbox`: `python:3.12-slim` + unpinned `pandas openpyxl python-docx pypdf`. No `python-pptx`, `pdfplumber`, `PyMuPDF`, `Pillow`, `defusedxml`, `libreoffice`, `poppler`, OCR.
- grep for `cap-drop`, `no-new-privileges`, `pids-limit`, `seccomp`, `runsc`, `ulimit` under `backend/app` and `docker/`: **no matches**.
- Per-workspace memory budget + FIFO queue in `budget.py` (already in product rules).

Implication: Mokinjay already has the hard part (an isolated, offline, read-only-root container with path-confined `ctx`). What is missing is the **typed, guarded tool layer** between the LLM and that container, and the **per-run state** (what has been read, with what hash) that makes read-before-write enforceable.

---

## 3. Evidence by system

### 3.1 Anthropic Claude Code (built-in tools) [V]
Source: https://code.claude.com/docs/en/tools-reference

| Tool | Behaviour relevant to us |
|---|---|
| `Read` | Line-numbered text. Images (PNG/JPEG/GIF/WebP) returned as visual content, auto-resized/recompressed; refuses image over 128 MB. PDFs: short ones whole; longer than 10 pages read with a `pages` param (e.g. `"1-5"`), max 20 pages per call, pages rendered via `pdftoppm` (poppler). `.ipynb`: all cells with outputs; error if cells exceed 256 KB or the token limit; refuses notebook over 100 MB. One call returns at most 25,000 tokens (env-tunable); refuses a whole text file over 256 KB; page with `offset`/`limit`. A truncated first page carries a `PARTIAL view` notice. `allow_large: true` exists in recent versions. |
| `Edit` | Exact string replace, no regex, no fuzzy match. `old_string` must match exactly **and appear exactly once**; otherwise supply more context or set `replace_all: true`. **Read-before-edit** is enforced: the file must have been read in this conversation, and a `PARTIAL view` read does not count (older models always need the read; notebooks and partial reads need it for every model). If the file changed on disk since the read, the edit still applies only when `old_string` matches current content exactly and unambiguously; the result tells the model the file carries other changes. |
| Non-UTF-8 files | `Edit` and `NotebookEdit` refuse files that are not valid UTF-8 (UTF-16 LE with BOM is allowed for Edit). Refused: legacy encodings (Windows-1252, Shift-JIS), binaries, UTF-8 with invalid bytes. Reason: they write the whole file back as UTF-8 and would replace undecodable bytes with U+FFFD. The error tells the model to use a shell command that preserves encoding. `Write` may still replace such a file, except when the new content contains U+FFFD (guards against writing back garbled text it just read). |
| `Write` | Create or overwrite; permission-gated like Edit. (Read-before-overwrite for existing files is documented in Claude Code's tool prompt [K]; the tools-reference page only states it for Edit.) |
| `Glob` | Patterns with `**`, results sorted by mtime, **capped at 100 files**, truncation flag in result, does not respect `.gitignore` by default. Null bytes in pattern/path are an error. |
| `Grep` | Built on ripgrep. Modes: `files_with_matches` (default), `content`, `count`. Params include `glob`, `type`, `multiline`, `head_limit`, `offset`. Respects `.gitignore`. Bad regex returns ripgrep's diagnostic so the model can fix it. |
| `NotebookEdit` | Cell-level edit of `.ipynb`; requires prior read; UTF-8 only. |
| Permissions | Read-like tools are no-prompt inside the working directory; Edit/Write/NotebookEdit/Bash prompt. Path-pattern deny rules (`Read`, `Edit`) are checked before anything else. |
| `MultiEdit` | Older Claude Code tool that applied several `old_string/new_string` edits to one file atomically in order [K]; not listed in the current reference, which suggests it was folded into repeated `Edit` calls. Do not build it first. |

### 3.2 Anthropic API tools [V]
Text editor tool: https://platform.claude.com/docs/en/agents-and-tools/tool-use/text-editor-tool

- Tool `str_replace_based_edit_tool` (type `text_editor_20250728`), schema-less (built into the model). **Client-side**: your code executes the commands.
- Commands and parameters: `view` (`path`, optional `view_range=[start,end]`, 1-indexed, `-1` = to end; also lists directories), `str_replace` (`path`, `old_str` must match exactly incl. whitespace, `new_str`), `create` (`path`, `file_text`), `insert` (`path`, `insert_line`, `insert_text`; line 0 = beginning). `undo_edit` exists only in the older `text_editor_20250124` (Sonnet 3.7) [K]; the current doc lists four commands.
- Optional config `max_characters` truncates `view` output (only newer tool version).
- Docs say: line numbers in `view` output are optional but essential for `view_range` and `insert_line`.
- Implementation guidance in the doc (this is the vendor's own checklist): validate paths to prevent traversal, create backups before changes, check permissions, **make sure replacements match exactly one location**, return `Error: Found N matches for replacement text. Please provide more context to make a unique match.` and `Error: No match found for replacement...` as tool results.

Memory tool: https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool [V]
- Client-side `/memories` directory. Doc states every path in every command must be validated: must start with `/memories`, resolve to canonical form and stay inside, reject `../`, `..\\`, URL-encoded `%2e%2e%2f`, use `pathlib.Path.resolve()` + `relative_to()`. Cap file sizes, cap characters returned by `view`, page with `view_range`, rename must not overwrite (`Error: The destination ... already exists`), expire old files.

Code execution tool + Files API: https://platform.claude.com/docs/en/agents-and-tools/tool-use/code-execution-tool [V]
- Server-side sandbox: Bash + file operations, Python 3.11, **no internet**, 5 GiB RAM, 5 GiB disk, 1 CPU, workspace-only file access, container expires 30 days (checkpointed after about 5 min idle). Files go in via Files API `container_upload` blocks.
- Preinstalled libraries named in the doc: pandas, numpy, scipy, scikit-learn, statsmodels, matplotlib, seaborn, pyarrow, **openpyxl, xlsxwriter, xlrd, pillow, python-pptx, python-docx, pypdf, pdfplumber, pypdfium2, pdf2image, pdfkit, tabula-py, reportlab, img2pdf**; CLI `unzip`, `unrar`, `7zip`, `rg`, `fd`, `sqlite`.
- Error codes: `unavailable`, `execution_time_exceeded`, `invalid_tool_input`, `too_many_requests`, `output_file_too_large`, `file_not_found`.

Anthropic Agent Skills for office formats [V]: https://github.com/anthropics/skills (`skills/xlsx`, `docx`, `pptx`, `pdf`). The XLSX skill (read in full) is the best primary source for round-trip pitfalls:
- Use `openpyxl` for formulas/formatting, `pandas` for bulk data; **two `load_workbook` passes** to read formulas and values (`data_only=True` yields cached values, default yields formulas).
- `data_only=True` then `save()` **permanently replaces formulas with literals**.
- openpyxl writes formulas with **no cached values**; a mandatory LibreOffice `recalc.py` step returns JSON `errors_found`/`not_computed`.
- `.xlsm` loses macros unless `keep_vba=True`; saving drops text boxes, shapes, slicers; rich text is flattened unless `rich_text=True`; merged cells: write only the top-left anchor; every new formula needs its own `number_format`.
- "Editing an existing file: match its conventions exactly... write only to designated input cells, leave every existing formula untouched."
- Pull request https://github.com/anthropics/skills/pull/1447 [S]: "Extraction now rejects symlink and path-traversal archive entries" for OOXML unpack, i.e. Anthropic hit zip-slip in its own docx/pptx editing pipeline (unzip, edit XML, rezip).

### 3.3 OpenAI [V unless tagged]
- **`apply_patch` tool** (Responses API): https://developers.openai.com/api/docs/guides/tools-apply-patch. The model emits `apply_patch_call` items, each one operation: `create_file`, `update_file` (V4A diff), `delete_file`, with `path`. Your harness applies it and returns `apply_patch_call_output` with `status: completed|failed` and an `output` string. The doc's own safety list: **path validation (prevent directory traversal, restrict to allowed dirs), backups or scratch copy, informative failure messages, atomicity decision (all-or-nothing vs per-file)**. The sample harness uses `open("x")` (exclusive create), refuses paths that resolve to the root or outside it, refuses symlink traversal in the TypeScript sample, and caps the loop at 8 tool turns.
- **V4A diff format** (GPT-4.1 prompting guide, with a reference `apply_patch.py`): https://developers.openai.com/cookbook/examples/gpt4-1_prompting_guide. Envelope `*** Begin Patch` ... `*** End Patch`; per file `*** Add File:` / `*** Update File:` / `*** Delete File:`; hunks use `-`/`+` lines with 3 lines of context, **no line numbers**, `@@ class X` / `@@ def y` anchors to disambiguate; paths **relative, never absolute**. Reference parser raises `DiffError` for missing sentinels. Known weakness noted in the same prompt: the shim prints "Done!" even when the patch failed, so warnings must be read before it. Mokinjay does not need V4A for documents; it matters only if we later support code-file multi-hunk edits.
- **Code Interpreter**: https://developers.openai.com/api/docs/guides/tools-code-interpreter. Container is a sandboxed VM; `memory_limit` tiers 1g (default)/4g/16g/64g fixed for the container's life; container **expires after 20 minutes idle**; files upload/generate inside; model cites generated files in message `annotations`; docs say "treat containers as ephemeral and store all data on your own systems".
- **file_search** (hosted vector-store retrieval over uploaded files; chunking about 800 tokens, no direct file edit) [S/K]. It is retrieval, not a file-manipulation tool. Mokinjay's product rules defer vector retrieval, so this is "later".
- Responses API file inputs (`input_file` with PDF text+page images) [K]: native PDF understanding without a tool.

### 3.4 Google Gemini [S]
- Code execution tool: Python only, **max 30 s per run**, up to 5 retries without re-prompting; numpy/pandas/matplotlib available (https://developers.googleblog.com/pt-br/gemini-20-deep-dive-code-execution and the Vertex docs).
- Gemini Files API (upload then reference by URI; multimodal PDF/image/audio/video input) [K, not fetched].
- **Gemini CLI** file tools [V]: https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/file-system.md. `replace` (file_path, **instruction** = semantic description, old_string, new_string, `allow_multiple` default false; **succeeds only if exactly one occurrence** unless allow_multiple) requires manual approval; `grep_search` (pattern, path, include) uses `git grep` when available; read-only tools need no confirmation.

### 3.5 OpenHands [V]
Source: https://github.com/OpenHands/software-agent-sdk (`openhands-tools/openhands/tools/file_editor/definition.py`).
- One tool, `str_replace_editor`-style `FileEditorTool`, commands `view | create | str_replace | insert | undo_edit`. Parameters: `path` (**absolute**), `file_text`, `old_str`, `new_str`, `insert_line` (>=0, insert AFTER that line), `view_range`.
- Behaviours written into the tool description: `view` = `cat -n` for files, 2-level listing of non-hidden entries for directories; **`create` refuses if the path already exists**; long output truncated and marked `<response clipped>`; `undo_edit` reverts the last edit to that path; `old_str` must match exactly and uniquely ("if not unique, the replacement will not be performed"), `old_str != new_str`; instruction to view before editing and to verify the parent dir before create; prefer batching several edits to the same file in one message.
- The observation object carries `old_content` and `new_content` so a diff is rendered for the user (`visualize_diff`), i.e. preview/audit is built in. Tool is "plain-text format" only.

### 3.6 SWE-agent ACI [V]
Sources: https://swe-agent.com/latest/background/aci/ and paper https://arxiv.org/abs/2405.15793.
- Commands: `open`, `goto`, `scroll_up/down`, `create`, `edit <n>:<m>` (line-range replace), `find_file`, `search_dir`, `search_file`, `submit`.
- **Linter-gated edit**: after an edit they run `flake8 --isolated --select=F821,F822,F831,E111,E112,E113,E999,E902`; if it reports new errors the edit is **reverted** and the model is shown the error, "how your edit would have looked", and the original snippet.
- Ablation (SWE-bench Lite, GPT-4 Turbo, 18.0% baseline): edit without linting 15.0% (-3.0), no edit command 10.3% (-7.7), file viewer 30 lines 14.3%, 100 lines 18.0%, whole file 12.7%; no search 15.7%, iterative search 12.0%, summarized search 18.0%. Failure data: after one failed edit, chance of eventual success drops from 90.5% to 57.2%; 23.4% of unresolved runs are "cascading failed edits".
- Design rules the authors state: show exactly 100 lines per view; search returns at most 50 results, listing only file names with matches; empty output returns "Your command ran successfully and did not produce any output."; actions and outputs complement each other so the model does no line arithmetic.

### 3.7 Aider edit formats [V]
Sources: https://aider.chat/docs/more/edit-formats.html, https://aider.chat/docs/unified-diffs.html, https://aider.chat/2024/08/14/code-in-json.html.
- Formats: `whole` (return the entire file; simple, slow, costly), `diff` (SEARCH/REPLACE blocks; efficient), `diff-fenced` (path inside the fence, for Gemini), `udiff` (simplified unified diff; made GPT-4 Turbo 3x less "lazy": 20% to 61% on their laziness benchmark), `editor-diff`/`editor-whole` for architect mode.
- Findings that matter to us: (a) a familiar, simple format beats structured JSON function calls for code edits because escaping code inside JSON hurts quality; (b) avoid brittle specifiers such as line numbers and line counts; (c) a rigid diff encourages rigour. Counterpoint: Anthropic and OpenAI both ship JSON-parameter edit tools and they work well on current models, so this is a model-by-model choice. For Mokinjay, JSON parameters are fine because tools are exact-match `old_str/new_str` (no line-number arithmetic).

### 3.8 OpenCode [V]
Source: https://opencode.ai/docs/tools/
- `read`: paged with `offset`/`limit`; **2,000 lines and 50 KiB per page**; lines cut at 2,000 chars; passes PNG/JPEG/GIF/WebP/PDF to the model up to 20 MiB; **"Other binary files fail."** `glob`: default limit 100, 30 s timeout. `grep`: default 100 lines, 30 s timeout, `literal` flag. `edit`: `path`, `oldString`, `newString`, `replaceAll`; must match exactly once. `write`: create/overwrite, creates parents, may run a formatter. `patch`: multi-file `*** Add/Update/Delete File`, **exposed only for supported GPT models; others get `edit`+`write`** (confirms model-specific edit formats). `shell`: 2-minute default timeout.

### 3.9 Codex CLI / Cursor / Manus / Devin
- Codex CLI: `apply_patch` (V4A envelope) plus a `shell` tool, sandboxed by Seatbelt/Landlock with approval modes [K]. The repo path I tried for the instructions file returned 404, so details are unverified.
- Cursor: tool set (`read_file`, `list_dir`, `grep_search`, `file_search`, `codebase_search`, `edit_file` with a separate "apply" model, `run_terminal_cmd`, `delete_file`) [K, from published prompt leaks; not fetched, low confidence]. The notable pattern is **a cheaper "apply" model turns a sketched edit into a full file**, which is the opposite of exact-match edit; skip.
- Manus / Devin: no primary documentation found. Do not cite them as evidence.

### 3.10 LangChain / deepagents / MCP [V unless tagged]
- **deepagents** (filesystem harness): https://docs.langchain.com/oss/python/deepagents/harness. Tools: `ls` (with size and mtime), `read_file` (line numbers, offset/limit; **returns multimodal content blocks for images, video, audio, PDF/PPT/PPTX**), `write_file`, `edit_file` (exact string replacement with global-replace mode), `delete`, `glob`, `grep` (files / content with context / counts), `execute` (sandbox backends only). Pluggable backends (state, local disk with `root_dir`, store, composite router, sandbox). Declarative **filesystem permissions** (path allow/deny per read/write). Backends that cannot delete hide the tool from the model.
- **LangChain `FileManagementToolkit`** [S]: `CopyFileTool, DeleteFileTool, FileSearchTool, MoveFileTool, ReadFileTool, WriteFileTool, ListDirectoryTool`, all constructed with `root_dir`; `selected_tools` allow-list. No edit tool, no read-before-write, no caps; it is the weak baseline. Prefer deepagents' design.
- LangChain sandbox integrations (LangSmith, AgentCore, Daytona, others) provide the same file tools plus `execute` against a remote container (https://docs.langchain.com/oss/python/deepagents/backends).
- **MCP filesystem server** [V]: https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem. Tools: `read_text_file` (`head` or `tail`, not both), `read_media_file`, `read_multiple_files`, `write_file`, `append_file`, `edit_file` (`edits[{oldText,newText}]`, `dryRun`), `create_directory`, `list_directory`, `list_directory_with_sizes`, `move_file`, `copy_file`, `search_files`, `directory_tree`, `get_file_info`, `list_allowed_directories`. Guards: allowed-directory roots, optional global `--read-only` mode that registers only `readOnlyHint` tools, per-directory read-only, **checks run on the resolved path so a symlink cannot route a write into a read-only dir**, `write_file` does not create parent dirs, NTFS alternate-data-stream refusal, preserves LF/CRLF, `edit_file`: if any edit has no match **none are applied** and the error quotes the closest lines with line numbers, tools annotated `readOnlyHint/idempotentHint/destructiveHint`, walk caps (100,000 entries). Doc-acknowledged gaps: writes are in place and **not crash-atomic**, and hard links bypass path checks.

### 3.11 Common pattern, one table

| Guard | Claude Code | Anthropic API editor | OpenHands | SWE-agent | MCP fs | OpenCode | Gemini CLI | deepagents |
|---|---|---|---|---|---|---|---|---|
| Read-before-edit enforced by tool | yes | no (prompted) | no (prompted) | implicit (open file) | no | no | no | no |
| Exact match required | yes | yes | yes | line range | yes + whitespace-trim fallback | yes | yes | yes |
| Unique match required | yes (`replace_all`) | yes (error) | yes | n/a | first match semantic per edit | yes (`replaceAll`) | yes (`allow_multiple`) | yes (global mode) |
| Stale-file handling | exact match against current content, notes drift | none | none | none | none | none | none | none |
| Paged read + caps | 25k tokens, 256 KB | `max_characters` | clipped output | 100 lines | `head`/`tail` | 2000 lines, 50 KiB | n/a | offset/limit |
| Binary/encoding refusal | UTF-8 only for edit | n/a | plain-text only | n/a | text vs media tools | other binaries fail | n/a | multimodal for media |
| Syntax gate | LSP diagnostics after edit | no | no | flake8 revert | no | formatter | no | no |
| Dry-run / diff / undo | diff shown | backups advised | `undo_edit`, diff | before/after shown | `dryRun` + git diff | formatter | user approval | n/a |
| Path confinement | working dirs + deny rules | advised | absolute paths | repo | allowed dirs, resolved symlinks | worktree check | trusted folders | `root_dir`, permissions |

Takeaway: **only Claude Code enforces read-before-edit and stale detection in code.** Everyone else relies on prompt text. Mokinjay is a server-side platform where the model could be any provider (including cheap custom endpoints), so it should enforce these in code.

---

## 4. File types: what to use and what goes wrong

Libraries below are those named by Anthropic's code-execution doc and skills [V], plus standard references. "Edit" for binary document formats means "load, change, save to a new file".

| Type | Read approach | Edit approach | Round-trip risks and guards |
|---|---|---|---|
| Text/code/Markdown/HTML/log | UTF-8 decode with explicit error handling; numbered lines; paged | exact `old/new` replace, whole-file create | encoding loss (non-UTF-8 refused, as Claude Code), CRLF vs LF (preserve, as MCP fs), BOM, trailing newline, syntax gate by type (`ast.parse` for `.py`, `json.loads`, `yaml.safe_load`) |
| CSV/TSV | stdlib `csv` or `pandas.read_csv` with `nrows`, sniffed delimiter, encoding fallback, dtype report | do not text-edit rows; use a table tool (read slice, write new CSV) | formula injection (cells starting `=`, `+`, `-`, `@`, tab, CR): OWASP "CSV Injection" [S, https://owasp.org/www-community/attacks/CSV_Injection]; mitigate on write by prefixing `'` when exporting for spreadsheet use or by flagging; number/date coercion by pandas; huge files: `nrows`/`chunksize` |
| JSON / YAML | `json.loads`, `yaml.safe_load` (never `yaml.load`) | structured edit by path or exact-match edit, then re-parse as a gate | `safe_load` only; comments lost on YAML round trip (use `ruamel.yaml` if preserving comments matters); key order; duplicate keys; large int precision |
| XLSX | `openpyxl.load_workbook(read_only=True)` for scans; two passes (formulas and `data_only=True`) as the Anthropic xlsx skill says; `pandas.read_excel` for bulk | `openpyxl` cell-level edit saved to a **new** file; never save a `data_only=True` workbook | openpyxl **does not guard against billion-laughs/quadratic blowup unless `defusedxml` is installed** [V, https://openpyxl.readthedocs.io/en/stable/]; formulas lose cached values until recalculated (LibreOffice); drops shapes, slicers, text boxes; `.xlsm` macros lost without `keep_vba=True`; merged cells; rich text flattened; xlsx is a zip: zip-bomb and zip-slip checks apply |
| XLS (legacy) | `xlrd` (read only) | convert to xlsx | macros/OLE; treat read-only |
| DOCX | `python-docx` paragraphs/tables; Markdown conversion (markitdown) for a quick view | `python-docx` run-level edits; keep runs to preserve formatting; for comments and tracked changes the Anthropic docx skill edits XML (unpack, edit, repack) [S] | replacing `paragraph.text` flattens run formatting (bold/italic/hyperlinks); headers/footers, text boxes, fields, tracked changes, comments are not in `paragraph` iteration; python-docx cannot render, so layout errors are invisible; zip + XML attack surface |
| PPTX | `python-pptx` slide shapes, text frames, notes | text-frame run edits, save new file | placeholders vs free shapes, group shapes, charts and SmartArt text not reachable; layout overflow invisible without rendering; zip + XML |
| PDF | `pypdf` text; `pdfplumber` for tables and layout; `pypdfium2`/`PyMuPDF` for rendering; `pdftoppm` for page images (Claude Code does this) [V]; OCR (Tesseract) for scans | creating: `reportlab`; merge/split/rotate/watermark/forms via `pypdf` (Anthropic pdf skill [S]). Treat PDF as **read-mostly** | scanned PDFs return empty text (detect and route to vision/OCR); encrypted PDFs; page-count and image-size limits; PyMuPDF is AGPL (licence check, repo rule "do not copy GPL code" applies to copied code, but AGPL linking is a decision for the owner); malformed streams can blow memory |
| Images | `Pillow` for metadata (`Image.open` is lazy), then pass to the vision model; OCR as a fallback tool | resize/crop/convert via Pillow into `/app/output` | **decompression bombs**: Pillow warns above `MAX_IMAGE_PIXELS` and raises `DecompressionBombError` above 2x [V, https://pillow.readthedocs.io/en/stable/reference/Image.html]; turn the warning into an error; restrict `formats=`; EXIF orientation; strip metadata on output; Claude Code resizes to the model's limits and caps at 128 MB [V] |
| Notebooks (.ipynb) | JSON; list cells with index and type; outputs optional | cell-level `replace/insert/delete` by cell id | Claude Code caps at 256 KB of cells / 100 MB file and requires the read first [V]; always re-validate JSON with `nbformat` |
| ZIP / archives | `zipfile.infolist()` listing only (names, sizes, ratios) | extract selected members to `/app/work` with checks | **zip-slip** (`../` and absolute member names; Snyk, CodeQL) [S, https://github.com/snyk/zip-slip-vulnerability]; symlink members (Anthropic's own fix, PR 1447 [S]); **zip bombs**: cap total uncompressed size, per-member size, member count, compression ratio, and nesting depth; never use `extractall` on untrusted input |
| XML in any format | `defusedxml` | n/a | Python docs: billion laughs, quadratic blowup, decompression bomb, large tokens (CVE-2023-52425), Expat < 2.7.2 may be vulnerable [V, https://docs.python.org/3/library/xml.html]; use `defusedxml` and check `pyexpat.EXPAT_VERSION` in the image |
| Office macros (`.xlsm .docm .pptm`), OLE, embedded objects | detect by extension and by `vbaProject.bin` in the zip | refuse to edit or require `keep_vba` path | macros never execute in our sandbox (no Office), but dropping them on save is silent data loss; report it |

---

## 5. Safe-parsing checklist (applies to every read/inspect tool)

1. Sniff the real type from magic bytes and extension; reject mismatch. Zip containers (`PK\x03\x04`) are inspected as OOXML only when they contain `[Content_Types].xml`.
2. Enforce a **maximum input size** per tool (Mokinjay upload cap is 95 MiB; tool caps should be lower per type, e.g. 20 MiB for XLSX/DOCX/PPTX, 50 MB for PDF, 20 MiB per image to match OpenCode [V]).
3. For zip containers: count members, sum `file_size`, compute ratio, reject above limits **before** opening with openpyxl/python-docx.
4. Install `defusedxml` in the image so openpyxl uses it (documented behaviour [V]). Check Expat version.
5. Set `PIL.Image.MAX_IMAGE_PIXELS` and escalate `DecompressionBombWarning` to an error.
6. Wall-clock timeout per tool call (existing `TOOL_TIMEOUT_S` 30 s) and memory budget (existing per-workspace budget).
7. Output caps: lines, bytes, chars per line, rows, pages, cells. Always report totals ("showing 1-100 of 4,812") and the next call to make.
8. Never evaluate formulas or run macros. Treat cell text as data when echoing it back to the model (it is prompt-injection input; the repo already says tool output is untrusted data).
9. Spreadsheet formula injection: sanitise on **write** when the file is meant to open in Excel, and flag on **read** cells starting with `= + - @`.

---

## 6. Sandbox hardening beyond what exists

Primary sources fetched: gVisor security model [V, https://gvisor.dev/docs/architecture_guide/security/]; Anthropic and OpenAI code-execution docs [V]. Firecracker and Docker flags are from background knowledge [K].

**What Mokinjay already has** (from `_run_command`): `--network none`, `--read-only`, non-root `1000:1000`, memory and CPU caps, `--memory-swap = memory`, tmpfs work/output with size caps, read-only data mount, `--rm`, hard lifetime via `sleep max_run`, per-workspace memory budget and queue, offline `ctx`.

**Gaps to close** (none of these flags appear anywhere in `backend/app` or `docker/`):

| Gap | Recommended flag or change | Why |
|---|---|---|
| Linux capabilities | `--cap-drop ALL` | default Docker set still includes e.g. `NET_RAW`, `CHOWN`, `SETUID`; an offline code runner needs none [K] |
| Privilege escalation | `--security-opt no-new-privileges` | blocks setuid escalation [K] |
| Process bomb | `--pids-limit 128` (value to tune) | fork bomb in 256 MB container still exhausts host PIDs; no limit today [K] |
| File-size and fd limits | `--ulimit fsize=...`, `--ulimit nofile=256`, `--ulimit nproc` | tmpfs size caps bytes but not a single runaway file or fd leak [K] |
| Syscall surface | keep Docker's default seccomp profile (do not pass `seccomp=unconfined`); consider a tighter custom profile | default profile blocks about 40-50 syscalls [K] |
| Kernel isolation | runtime `runsc` (gVisor) via `--runtime=runsc`, or Firecracker/Kata microVMs | gVisor intercepts all syscalls in a user-space Sentry so a kernel bug is not directly reachable from untrusted code; it does **not** stop hardware side channels [V]. This is what code-interpreter vendors do (OpenAI containers are "fully sandboxed virtual machines" [V]); Docker alone shares the host kernel |
| Writable IPC mount | the IPC dir is mounted `rw`; keep it a dedicated directory containing only the socket | already specific; just never mount anything else rw |
| `/app/output` `mode=1777` tmpfs | acceptable; add `noexec,nosuid,nodev` to both tmpfs mounts | prevents executing dropped binaries and device nodes [K] |
| Output collection | enforce **max files, max per-file bytes, max total bytes, allowed names/extensions, no symlinks/devices/FIFOs** at collection; today `GeneratedFile` can place up to 64 MB into host memory | OpenAI/Anthropic both bound files returned (Anthropic error `output_file_too_large` [V]); symlinks in output could be followed by `docker cp` [K] |
| Image supply chain | pin library versions and the base image digest; add `defusedxml`; remove `pip` from final image if not needed | Dockerfile comment says image tag is the pin, but the libraries inside are not version-pinned, so rebuilds drift (repo tech rule says pin exact versions) |
| Per-run ephemerality | already per-run container + tmpfs; keep it. Do not reuse containers across tenants. OpenAI expires at 20 min idle, Anthropic 30 days; Mokinjay runs for the life of one run, which is stricter than either | |
| Timeouts | per-call 30 s, run lifetime 1800 s: fine. Add a "kill and report" path so a stuck tool call does not wedge the kernel socket | |
| Tool-call rate and loop limits | cap tool turns per run (OpenAI's sample caps at 8 patch turns [V]); the repo's `ToolFailureLimitMiddleware` (3 failures) already covers repeated failure | |

---

## 7. Recommendation for Mokinjay

### 7.1 Principle

Make the file tools **host-defined, typed, and enforced in code**. The model supplies small JSON arguments; trusted code (baked into the sandbox image, invoked through the existing `execute_tool`/`ToolSource` path or a sibling "fileops" entry in the kernel) does the work. Do not rely on prompt text for read-before-write. Keep `execute_python` as the escape hatch, but add a system-prompt rule: "use the file tools first; use `execute_python` only when no file tool fits". The owner's wording ("shouldn't be optional") means these tools attach to **every agent that has any file, folder or upload attached**, and cannot be unchecked in the agent config UI. (If an agent has no files, attaching them is pointless; confirm in section 9.)

### 7.2 Storage model that makes edits safe

Inputs live in `/app/data` read-only; the file library originals must never change. So:

- Editing is **copy-on-write**: `edit_file` and `write_file` write to `/app/output/<name>` (the "working copy"). The first edit of an input copies it to output; later edits operate on the working copy. The library file is untouched.
- The tool resolves a path name against **output first, then data** for reads, so the model always sees the latest version and never needs to know the difference. It reports which one it read (`source: output|input`).
- The run returns generated files by name (existing behaviour); the caller decides whether to persist as a new library version. Whether "save back into the library" is allowed is an owner decision (section 9).

### 7.3 Per-run ledger (state that enables the guards)

A dict kept host-side (or in the kernel namespace, which persists across calls in a run) keyed by canonical path:

```
{ path: { sha256, size, mtime_ns, read_complete: bool, read_ranges: [...], source: "input"|"output" } }
```

- `read_file` updates it. A read cut short by a cap sets `read_complete=False` (same idea as Claude Code's `PARTIAL view` not counting [V]).
- `edit_file` requires a ledger entry, recomputes the current SHA-256, and compares.
- `write_file` on an **existing** path requires a ledger entry (read) too; on a **new** path it needs none and uses exclusive create.

### 7.4 The mandatory set

All paths are relative to a virtual root that maps to `data` plus `output`; absolute paths and `..` are rejected (reuse `Context._inside`). Every tool returns JSON with `ok`, a human string for the model, and machine fields. Every error says what to do next.

| # | Tool | Signature (JSON args) | Kind | Guard rules |
|---|---|---|---|---|
| 1 | `list_files` | `path="."`, `recursive=false`, `limit=200`, `offset=0` | read | returns name, size, type (sniffed), mtime, source; stable sort; truncation flag with next offset; hides dotfiles unless asked; never follows symlinks |
| 2 | `find_files` | `pattern` (glob), `path="."`, `limit=100` | read | `**` supported; cap 100 (Claude Code, OpenCode [V]); null byte = error; sorted by mtime; truncation flag |
| 3 | `grep_files` | `pattern`, `path`, `glob?`, `literal=false`, `output="files"|"content"|"count"`, `context=0`, `limit=100` | read | text files only; regex timeout; returns file list by default (SWE-agent: list files, not context [V]); capped at 50-100 results; invalid regex returns the diagnostic |
| 4 | `read_file` | `path`, `offset=1`, `limit=200`, `pages?` (PDF), `sheet?`/`range?` (XLSX), `as="auto"` | read | dispatches by sniffed type: text (numbered lines, UTF-8, 2000-char line cap), CSV (header + rows slice + dtypes + total rows), XLSX (sheet list, used range, a cell window, formulas and values), DOCX (paragraph index + text, tables as rows), PPTX (slide index, shape text, notes), PDF (page range, text; says "no text layer, use vision/OCR" when empty), image (returns image block if model has vision, else metadata), ipynb (cells by index), zip (member listing, no extract). Caps per call; always prints `showing X-Y of N` and the next call. Updates ledger. Refuses unknown binary with the type it detected |
| 5 | `inspect_file` | `path` | read | cheap metadata only: type, size, encoding guess, line count, sheets, page count, image dimensions, macro/encryption flags, zip ratio. Recommended first call; avoids reading to find out |
| 6 | `edit_file` | `path`, `old_string`, `new_string`, `replace_all=false`, `dry_run=false` | mutating | **text-like files only** (code, md, txt, json, yaml, csv-as-text, html, ipynb source). Requires ledger entry with `read_complete` or a range covering `old_string`; recompute SHA-256 and reject if it differs from the ledger (`file changed since read; read again`) unless the exact-match rule below holds; `old_string` must appear exactly once or `replace_all`; zero matches returns closest lines with line numbers (MCP behaviour [V]); `old != new`; preserves LF/CRLF and BOM; refuses non-UTF-8; syntax gate by extension (`ast.parse`, `json`, `yaml.safe_load`) reverts on failure and shows before/after (SWE-agent [V]); writes via temp file + `os.replace` (atomic; fixes MCP's documented gap [V]); returns a unified diff |
| 7 | `write_file` | `path`, `content`, `overwrite=false` | mutating | new file: exclusive create (`open("x")`, as in OpenAI's sample harness [V]), parent dirs allowed only under output; existing file: needs `overwrite=true` **and** a ledger read entry; size cap; atomic temp+rename; rejects `U+FFFD` in content when overwriting a file that was read with replacement characters (Claude Code [V]); extension allow-list for output |
| 8 | `edit_table` / `edit_document` (see 7.5) | typed ops | mutating | structured edits for XLSX/DOCX/PPTX |
| 9 | `diff_file` | `path`, `against="original"` | read | unified diff between the working copy in `/app/output` and the original in `/app/data`; lets the model verify its own work |

Notes on set size: 8 or 9 tools is within what Claude Code and deepagents expose. `delete`, `move`, `copy` are intentionally absent in v1 (no need; copy-on-write makes "delete the original" meaningless and the library delete rules are product-level).

### 7.5 Binary document edits (the part nobody ships as a tool)

Vendors leave this to code plus instructions. For Mokinjay v1, ship **narrow typed operations** rather than free Python, so the common cases cannot corrupt a file, and let everything else fall through to `execute_python` with a **skill-style instruction block** (Anthropic's approach [V]):

- `edit_table` (XLSX/CSV): ops `set_cells [{sheet, cell, value|formula}]`, `append_rows`, `insert_column`, `rename_sheet`. Rules: load with `openpyxl` (never `data_only=True` for the editable copy), refuse `.xlsm` unless `keep_vba` is chosen explicitly, write only to the output copy, refuse overwriting existing formula cells unless `allow_formula_overwrite=true`, warn that cached values need recalculation, report dropped features (shapes/slicers) if detected, sanitise leading `= + - @` for CSV exports.
- `edit_document` (DOCX/PPTX): ops `replace_text {old, new, scope}` that edits **runs** (not `paragraph.text`) to preserve formatting; `append_paragraph`; `set_table_cell`; for PPTX `set_shape_text`. Rule: if `old` spans multiple runs, say so and apply the safe run-merge, never silently flatten.
- PDF: read-only in v1 (`read_file` with `pages`). Writing PDFs is `execute_python`.
- Image: read-only plus `execute_python` (Pillow).

Build order is in 7.7; the typed binary edits are "later", because they are the largest piece of new code.

### 7.6 How this maps to existing sandbox-backed execution

- Tool definitions: new LangChain `StructuredTool`s in `agent_tools.py` next to `sandbox_python_tool` (same `asyncio.to_thread` + `TOOL_TIMEOUT_S` + `_truncate` pattern), registered unconditionally when the run has files. The resilience middleware (retry/error/failure-limit) already wraps them.
- Execution: a small, versioned `fileops` module baked into `Dockerfile.sandbox` beside `kernel.py` (same reasoning as the Dockerfile comment: no network, no mounted code). The host sends `{tool, args}`; the kernel calls it and returns JSON. This reuses the socket protocol (`protocol.py`) and the `execute_tool` path rather than inventing a second one, and keeps all file logic inside the isolated container where the files are.
- Ledger: kept in the kernel's persistent namespace for the run (statefulness already documented in `kernel._run_tool`), so it dies with the run. Subagents get their own ledger (no sharing).
- Outputs: `/app/output` stays the only writable result area. Add the collection caps from section 6.
- No new network surface: nothing here touches `ctx.http` or `ctx.database` (the repo deliberately has neither).
- The image needs: `python-pptx`, `pdfplumber` (or `pypdfium2`), `Pillow`, `defusedxml`, `markitdown`-style converter (optional), pinned versions. Optional later: `poppler-utils` (page images), `tesseract` (OCR), LibreOffice (recalc and render checks, large image).

### 7.7 Build now vs later

**Now (v1, makes the model stop getting lost):**
1. Ledger + `inspect_file`, `list_files`, `find_files`, `grep_files`, `read_file` for text, CSV, JSON, XLSX, DOCX, PPTX, PDF text, image metadata.
2. `edit_file` (exact, unique, read-before-edit, SHA-256 stale check, atomic write, syntax gate, diff) and `write_file` (exclusive create, overwrite gated).
3. Sandbox flags: `--cap-drop ALL`, `no-new-privileges`, `--pids-limit`, ulimits, `noexec,nosuid,nodev` tmpfs, output-collection caps; add `defusedxml`, pin libraries.
4. System-prompt rule: tools first; `execute_python` for the rest; never claim a file was edited without a `diff_file` or the edit diff.
5. Repository tests: ledger/guard unit tests using the existing test patterns (`ScriptedChatModel` in `unit_tests/fakes.py` for tool-calling tests).

**Later:**
- `edit_table` and `edit_document` typed ops; `diff_file` for binary docs (render-to-text diff).
- Notebook cell tools; archive extraction tool with zip-slip/bomb guards.
- PDF page images (poppler) and OCR; vision input path (ties to the owner's image/file-upload feature: image-capable models get image blocks from `read_file`; others get metadata and OCR text).
- gVisor/Firecracker runtime; seccomp custom profile.
- V4A `apply_patch` for multi-hunk code edits on GPT models (OpenCode does this per model [V]); only if code editing becomes a real use case.
- `file_search`-style retrieval (explicitly deferred in product rules).
- Persisting edits back to the library as versions.

---

## 8. Failure modes and the guard that addresses each

| Failure mode | Guard | Where enforced | Evidence it works |
|---|---|---|---|
| Write/edit without reading | Ledger entry required; `read_complete` or covering range | `edit_file`, `write_file(overwrite)` | Claude Code enforces it and states a partial read does not count [V] |
| Stale write (file changed since read) | SHA-256 + size + mtime compared at write time; reject with "read again"; within a run only the agent writes `/app/output`, so staleness mostly arises from parallel tool calls and subagents | `edit_file`, `write_file` | Claude Code compares against current content [V]; MCP fs has none [V] |
| Ambiguous match | exactly-once rule, `replace_all` opt-in, error shows N and candidate lines | `edit_file` | all edit tools surveyed [V] |
| Zero match / whitespace drift | exact match only; error quotes closest lines with numbers | `edit_file` | MCP fs `edit_file` errors [V] |
| Binary read as text | magic-byte sniff; refuse text read of unknown binary; typed readers for OOXML/PDF/images | `read_file`, `inspect_file` | OpenCode "other binary files fail" [V] |
| Wrong encoding / mojibake | UTF-8 only for edit; BOM and line-ending preservation; reject U+FFFD on overwrite | `edit_file`, `write_file` | Claude Code non-UTF-8 rules [V] |
| Path escape (`..`, absolute, symlink, hard link) | single resolver, canonical path inside root; reject symlinks and non-regular files; check on resolved path | all tools | Anthropic memory-tool and OpenAI apply_patch guidance [V]; MCP fs resolved-path check [V] |
| Oversize output flooding context | line/byte/char caps, row/page/cell windows, `showing X of N` | `read_file`, `grep_files`, `list_files` | SWE-agent 100-line window ablation [V]; Claude Code 25k-token cap [V] |
| Partial / torn writes | write temp file in same dir then `os.replace`; fsync; never edit in place | `edit_file`, `write_file` | MCP fs states its in-place write is not crash-atomic [V] |
| Edit that breaks syntax (code, JSON, YAML) | parse gate and revert with before/after | `edit_file` | SWE-agent linting ablation, -3.0 points without [V] |
| Cascading failed edits | failure limit per tool (exists), error text says "do not repeat the same call" | middleware + tool text | SWE-agent: recovery odds 90.5% to 57.2% after one failure [V] |
| Lost formatting in DOCX round trip | run-level edits, never `paragraph.text =`; typed op reports multi-run matches | `edit_document` (later), instruction block (now) | python-docx behaviour [K]; Anthropic docx skill [S] |
| Lost formulas / macros / shapes in XLSX round trip | never save `data_only=True`; `keep_vba` for `.xlsm`; detect shapes/slicers and warn; recalc check | `edit_table` (later), instruction block (now) | Anthropic xlsx skill [V] |
| Formula injection on CSV/XLSX export | neutralise leading `= + - @` on write when for Excel; flag on read | `write_file`, `edit_table` | OWASP CSV injection [S] |
| Zip bomb / zip-slip / XML entity expansion | pre-open zip stats, member and ratio caps, no `extractall`, `defusedxml` | `inspect_file`, `read_file`, archive tool | Python XML docs, openpyxl docs, Anthropic PR 1447 [V/S] |
| Image decompression bomb | `MAX_IMAGE_PIXELS`, warnings as errors, size cap | `read_file` (image), `inspect_file` | Pillow docs [V] |
| Overwrite of original library file | copy-on-write; originals mounted `:ro` | architecture | Mokinjay `:ro` data mount |
| Accidental clobber of an existing output | `write_file` exclusive create unless `overwrite` and read | `write_file` | OpenHands `create` refuses existing path [V] |
| Runaway files from code escape hatch | tmpfs size caps, collection caps, ulimit fsize | sandbox | section 6 |
| Prompt injection via file content | tool output wrapped and labelled as data; no tool can fetch network | prompt + tool text | repo rule "tool output is data" |
| Silent "success" with no change | return diff or "no changes"; `old==new` rejected | `edit_file` | SWE-agent "empty output" message [V] |

---

## 9. Choices the owner must make

1. **Attach condition.** Mandatory on every agent, or only on agents that have files/folders/uploads attached? (Recommendation: attach whenever the agent has any file source or upload enabled; always hidden from the agent config as a toggle.)
2. **Writeback.** May an edit ever replace a library file, or are edits always new output files (copy-on-write) that the user explicitly saves as a new version? (Recommendation: output-only in v1.)
3. **Escape hatch.** Keep `execute_python` for all agents, or only when the owner enables it per agent? Today it is the only file tool. (Recommendation: keep, with the prompt rule "file tools first".)
4. **Binary document editing scope.** v1 read-only for DOCX/PPTX/PDF/XLSX with `execute_python` for edits, or invest in typed `edit_table`/`edit_document` now? (Recommendation: read-only v1; typed ops next.)
5. **Per-type size caps.** Upload cap is 95 MiB; sandbox memory default is 256 MB at 0.5 CPU. Pick caps per type (suggested: 20 MiB OOXML, 50 MB PDF, 20 MiB image) and decide whether larger files are refused or routed to a bigger sandbox tier (`budget.py` tiers).
6. **Runtime hardening level.** Docker flags only (cheap, immediate), or also gVisor `runsc`/Firecracker (extra infrastructure and a deployment dependency)? (Recommendation: flags now, gVisor evaluated later.)
7. **OCR and vision.** Add Tesseract/poppler to the image now (image size, licences), or rely on vision-capable models and report "no text layer" otherwise? This couples to the image-support work the owner already planned.
8. **PDF/AGPL.** PyMuPDF is AGPL; `pypdf`+`pdfplumber`+`pypdfium2` are permissive. Do we allow PyMuPDF? (Recommendation: no.)
9. **Image size/rebuild.** LibreOffice (recalc and render checks) makes the sandbox image several hundred MB; accept for XLSX/DOCX correctness or defer?
10. **Edit format.** Exact-match `old_string/new_string` (recommended: used by Claude Code, OpenHands, OpenCode, Gemini CLI) vs also supporting a V4A patch tool for GPT models. (Recommendation: exact-match only in v1.)
11. **Subagents.** Share the parent's ledger or isolate? (Recommendation: isolate; subagents must read for themselves.)
12. **Naming and prompt text.** Final tool names and the "when to use each" system-prompt block need owner sign-off since they are product-visible in activity cards.

---

## 10. Confidence and gaps

- High confidence (read primary docs this session): Claude Code tool behaviours, Anthropic text editor/memory/code-execution docs and xlsx skill, OpenAI apply_patch and Code Interpreter docs, V4A format, MCP filesystem server, OpenHands editor source, SWE-agent paper/docs, Aider docs, OpenCode docs, Gemini CLI file-system doc, deepagents harness doc, gVisor security doc, Pillow/Python XML/openpyxl security notes.
- Medium (search snippets only): Anthropic docx/pptx/pdf skills detail, PR 1447, Gemini 30 s limit, LangChain `FileManagementToolkit` tool names, OWASP CSV injection, Zip Slip sources.
- Not verified (background knowledge, flagged [K]): Docker flag semantics (`--cap-drop`, `no-new-privileges`, `--pids-limit`, seccomp default profile), Firecracker/Kata, Codex CLI sandboxing, Cursor tool list, Claude Code `Write` read-before-overwrite and `MultiEdit`, `undo_edit` only in older editor version, python-docx/python-pptx limitations, OpenAI `file_search` chunking, Gemini Files API.
- No primary documentation was found for Manus or Devin tool sets; they are excluded as evidence.
- Page versions drift: the vendor docs fetched here reference model names and tool versions that may change. Re-check tool version strings before copying any parameter name into code.

## 11. Key source URLs

- Claude Code tools: https://code.claude.com/docs/en/tools-reference
- Anthropic text editor tool: https://platform.claude.com/docs/en/agents-and-tools/tool-use/text-editor-tool
- Anthropic memory tool: https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool
- Anthropic code execution tool: https://platform.claude.com/docs/en/agents-and-tools/tool-use/code-execution-tool
- Anthropic skills (xlsx/docx/pptx/pdf): https://github.com/anthropics/skills
- OpenAI apply_patch: https://developers.openai.com/api/docs/guides/tools-apply-patch
- OpenAI V4A and reference harness: https://developers.openai.com/cookbook/examples/gpt4-1_prompting_guide
- OpenAI Code Interpreter: https://developers.openai.com/api/docs/guides/tools-code-interpreter
- Gemini CLI file tools: https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/file-system.md
- OpenHands file editor: https://github.com/OpenHands/software-agent-sdk (`openhands-tools/openhands/tools/file_editor/definition.py`)
- SWE-agent ACI: https://swe-agent.com/latest/background/aci/ and https://arxiv.org/abs/2405.15793
- Aider edit formats: https://aider.chat/docs/more/edit-formats.html, https://aider.chat/docs/unified-diffs.html, https://aider.chat/2024/08/14/code-in-json.html
- OpenCode tools: https://opencode.ai/docs/tools/
- deepagents harness/backends: https://docs.langchain.com/oss/python/deepagents/harness, https://docs.langchain.com/oss/python/deepagents/backends
- MCP filesystem server: https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem
- gVisor security model: https://gvisor.dev/docs/architecture_guide/security/
- Python XML security: https://docs.python.org/3/library/xml.html
- openpyxl security note: https://openpyxl.readthedocs.io/en/stable/
- Pillow decompression bombs: https://pillow.readthedocs.io/en/stable/reference/Image.html
- Zip Slip: https://github.com/snyk/zip-slip-vulnerability
- OWASP CSV injection: https://owasp.org/www-community/attacks/CSV_Injection
