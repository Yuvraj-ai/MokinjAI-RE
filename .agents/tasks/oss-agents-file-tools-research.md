# Open-source coding agents: file tools and guardrails (read-only research)

Scope: pi (badlogic/pi-mono), omp (can1357/oh-my-pi), openclaude, OpenCode, Codex CLI, Gemini CLI, Cline, Roo Code, Kilo Code, Goose, Crush, Continue.
Method: shallow `git clone --depth 1` into `/tmp/oss-agents` (since deleted) and reading the tool source. Clone commits: pi-mono f60ee7a, oh-my-pi fa108d3, opencode 6c26549, codex dd6d2c3, gemini-cli 60f8082, cline cbc7d14, Roo-Code b867ec9, kilocode 70bde71, goose d1438fd, crush 7591838, continue 5522c6f.
Nothing was executed or benchmarked by me. No source was copied into Mokinjay; quotes are 25 words or fewer.
Path convention: paths are relative to the repo root named in each section. Base URL for each repo is `https://github.com/<owner>/<repo>/blob/main/<path>`.

---

## 1. Summary answer

1. **The common core is the same across almost all agents:** a `read` tool with line paging and output caps, an exact-text `edit` (old string must be unique, or an explicit replace-all flag), and a whole-file `write` described as "new files or full rewrites only". Everything else (fuzzy matching, staleness checks, hash anchors, patches) is a variation on how to make that edit fail safely instead of corrupting a file.
2. **Only some agents enforce "read before edit" in code.** Crush does (`internal/agent/tools/edit.go`, `write.go`). OpenCode did in v1.2.0 (`file/time.ts`). Others only say it in the tool description (Gemini legacy, Continue, Roo error text). Pi, Goose, Cline's editor and the current OpenCode `dev` core have no read-tracking in the code I read. oh-my-pi gets the same effect differently: a hashline edit must carry a 4-hex snapshot tag from a prior `read`, and edits to lines the model never saw are rejected.
3. **Hash/line-anchored editing exists and is verified, but it is not per-line hashing today.** The omp blog (Feb 2026) described a 2-3 char hash per line (`2:f1|...`). The current repo code uses a file-level 4-hex snapshot tag `[path#TAG]` plus line numbers, with stale-tag recovery by remapping anchors. See section 3.2.
4. **The only published multi-model evidence for edit formats is the omp author's own benchmark** (16 models, 180 React bug-fix tasks, 3 runs). It says `patch` formats fail most for models not trained on them, and hashline matches or beats exact replace for most models. It is vendor-run, one codebase, and mutation-revert tasks. Treat the direction as credible and the magnitudes as unreplicated. Aider's older benchmarks and JetBrains Diff-XYZ agree that the format matters, and disagree on which format wins.
5. **Path confinement is weak or absent in nearly every agent**; they rely on OS sandboxes or approval prompts. Cline's editor confines only relative paths; absolute paths pass. For Mokinjay the Docker sandbox is the confinement, so the useful borrowings are correctness guards (staleness, uniqueness, truncation, line endings), not path jails.
6. **Licences:** no GPL anywhere. MIT: pi, omp, OpenCode, Kilo. Apache-2.0: Codex, Gemini CLI, Cline, Roo Code, Goose, Continue. Crush is FSL-1.1-MIT (source-available, converts to MIT later). openclaude is MIT only for its own changes on top of Anthropic's proprietary leaked Claude Code source, so it is not a usable reference or source (see 3.3).

---

## 2. Comparison table

Legend: Y = enforced in code I read. D = only in tool description or prompt. N = not found in the files I read. "?" = not checked.

| Agent (licence) | File tools | Edit strategy | Read-before-edit / staleness | Match rule | Path confinement | Read caps | Binary / image | Line ending / BOM | Diff / undo / approval |
|---|---|---|---|---|---|---|---|---|---|
| **pi** (MIT) | `read`, `write`, `edit`, `find`, `grep`, `ls`, `bash` | Exact replace, multi-edit array, matched against original | N (D: "use read instead of cat") | Exact, then NFKC + smart-quote/dash/space + trailing-ws fuzzy; duplicate = error; overlapping edits = error | N found (`~` and `@` expansion only) | 2000 lines or 50 KB; grep 100 matches, 500 chars/line; find 1000 | Images by MIME sniff, auto-resized to 2000x2000 / 4.5 MB base64 | BOM stripped then restored; CRLF preserved by splicing | Diff computed before write; no undo; no approval (YOLO by design) |
| **omp** (MIT) | `read`, `edit`, `write`, `grep`, `glob`, `find`, `ast_edit`, `bash`, `checkpoint`, `rewind`, ... | Default `hashline` (line numbers + snapshot tag); modes `patch`, `replace`, `apply_patch`, `sloppy`, `magic` | Y: tag from a prior `read`; unseen lines rejected; stale tag recovered only if remap is safe | Hashline: anchors; replace/patch have fuzzy tiers in `crates/edit/src/fuzzy.rs` | Y: `path_policy.rs` enforces write targets, canonicalises symlinks, refuses URI-shaped paths | `read.defaultLimit` 300; image input 20 MB | Many formats: PDF, DOCX, XLSX, SQLite, archives, images | CRLF and BOM re-applied on `write`; kept by `edit` | `checkpoint`/`rewind`; approval tiers read/write/exec; modes always-ask to yolo |
| **openclaude** (MIT on additions; Claude Code base is proprietary) | Claude Code's tools | See other report | See other report | See other report | See other report | See other report | See other report | See other report | Not reviewed (3.3) |
| **OpenCode dev core** (MIT) | `read`, `edit`, `write`, `patch`, `glob`, `grep` | Exact replace with `replaceAll`; three match tiers; separate `patch` tool | N in this tree (TODO for undo/snapshots) | Exact, then Unicode-punctuation, then trailing-ws; multiple matches fail | Y: resolves in Location; outside paths need `external_directory` approval | 2000 lines / 50 KB / 2000 chars per line | Binary refused; images and PDF up to 20 MB | LF view for matching, endings mapped back per line; BOM kept | Diff in permission prompt; formatter runs after write |
| **OpenCode v1.2.0** (MIT) | same names | Exact replace with 9-replacer cascade | Y: `FileTime.assert` (per-session read time vs file mtime) | Cascade incl. block-anchor similarity (threshold 0.0 single candidate) | `assertExternalDirectory` | 2000 lines / 50 KB / 2000 chars | `isBinaryFile` ext list + 30% non-printable | CRLF normalised | Permission prompt with diff; LSP diagnostics after write |
| **Kilo Code** (MIT) | OpenCode fork (`packages/opencode/src/tool`) | Same cascade, thresholds raised to 0.65 | N found | Same cascade | `assertExternalDirectoryEffect`, `assertMutablePath` | OpenCode's | OpenCode's | `Bom.split`, CRLF helpers | Permission-based |
| **Codex CLI** (Apache-2.0) | `apply_patch` (freeform grammar), `view_image`, shell for reads | Patch envelope `*** Begin Patch` with Add/Update/Delete/Move | N (no read tool; reads via shell) | Line seek: exact, rstrip, trim, Unicode-normalised | Sandbox writable roots + approval (`safety.rs`) | n/a (shell) | `view_image` resizes; detail high/original | Per-line endings kept, inserts use file's first ending | Applied-delta returned (`AppliedPatchDelta`); sandbox + approval policy |
| **Gemini CLI** (Apache-2.0) | `read_file`, `read_many_files`, `write_file`, `replace`, `glob`, `grep`, `ls` | Exact replace + `allow_multiple`; `instruction` param | D (legacy descr.: "Always use read_file ... before") | exact, flexible, regex, fuzzy (10% weighted), then LLM "edit fixer" | Y: `config.validatePathAccess` (workspace + allowlist) | 2000 lines, 2000 chars/line, 20 MB | `isbinaryfile`; images, audio, PDF | BOM detect for UTF-8/16/32; trailing newline restored | User can modify `new_string` in diff UI; omission-placeholder rejection |
| **Cline** (Apache-2.0, SDK rewrite) | `read_files`, `editor`, `apply_patch`, `search_codebase`, `run_commands` | `editor`: exact replace / insert_line / create | N | Exact, unique only | Relative paths confined; absolute accepted | 2000 lines, 2000 chars/line, 48k chars; file 10 MB | Images by extension; other binary refused | EOL detected and applied to both strings | Diff string returned (maxDiffLines) |
| **Roo Code** (Apache-2.0) | `read_file`, `write_to_file`, `apply_diff`, `edit`, `search_replace`, `apply_patch`, `list_files`, `search_files` | SEARCH/REPLACE blocks with Levenshtein fuzzy | D (error says to re-read) | Default threshold 1.0 (exact); configurable down to 0.9; 40 buffer lines | `.rooignore`, write-protected config files, outside-workspace flag | 2000 lines, 2000 chars/line | Image size caps | ? | Approval UI, `ToolRepetitionDetector` (3 identical calls) |
| **Goose** (Apache-2.0) | `write`, `edit`, `tree`, `shell`, `read_image` | `edit` before/after exact unique | N (reads via shell) | Exact; 0 matches returns "Did you mean" + 20-line preview | N (absolute paths pass) | `read_image` 20 MB; PNG/JPEG/GIF/WebP only | Image decode validated | `read_to_string` (UTF-8 only) | None in `edit.rs` |
| **Crush** (FSL-1.1-MIT) | `view`, `edit`, `multiedit`, `write`, `glob`, `grep`, `ls`, `lsp_replace_symbol`, `lsp_rename` | Exact replace + whitespace-tolerant fallback with re-indent | Y: `filetracker`; "you must read the file before editing it" | Exact, then whitespace-normalised; result flagged to the model | Permission service; workingDir join | `view`: 200 KB, default 200 lines, 2000 chars/line | Images supported by `view` | ? | Permission with diff; file history service |
| **Continue** (Apache-2.0) | `read_file`, `read_file_range`, `edit_existing_file`, `single_find_and_replace`, `multi_edit`, `create_new_file`, `grep_search`, `file_glob_search` | Two modes: lazy-diff "changes" applied by a model, and exact replace | D ("ALWAYS use read_file just before making edits") | exact, trimmed, case-insensitive, whitespace-ignored (fuzzy Jaro-Winkler is commented out) | Workspace resolve; `isSecurityConcern` blocks `.env`, keys, etc. | File > half the model context is refused | ? | ? | Diff in IDE, user accept/reject |

---

## 3. Evidence per agent

### 3.1 pi (badlogic/pi-mono, `packages/coding-agent`) - MIT
Source: `packages/coding-agent/src/core/tools/` (https://github.com/badlogic/pi-mono/tree/main/packages/coding-agent/src/core/tools). Licence: `LICENSE`, "MIT License ... Earendil Inc".

- **Tools:** `read.ts`, `write.ts`, `edit.ts`, `find.ts`, `grep.ts`, `ls.ts`, `bash.ts`, `powershell.ts`. The README says pi "skips features like sub-agents and plan mode" (`packages/coding-agent/README.md`).
- **edit schema** (`edit.ts`): `{ path: string, edits: [{ oldText, newText }] }`. Each `oldText` "must be unique in the original file and must not overlap with any other edits[].oldText". Edits match the original, not incrementally.
- **Input repair** (`prepareEditArguments`, `edit.ts`): accepts `edits` as a JSON string or a single object, because "Some models (Opus 4.6, GLM-5.1) send edits as a JSON string". Legacy top-level `oldText/newText` are folded into `edits`. Useful because it shows real-world tool-call malformations.
- **Matching** (`edit-diff.ts`): `fuzzyFindText` tries exact first, then `normalizeForFuzzyMatch` (NFKC, trailing whitespace per line, smart quotes, Unicode dashes, special spaces). Errors: "Found N occurrences ... must be unique", "edits[i] and edits[j] overlap", and "No changes made ... produced identical content".
- **Write order:** diff is generated before the write, "so diff computation cannot fail after the write" (`edit.ts`). Result carries `diff`, `patch`, `firstChangedLine`.
- **BOM and line endings** (`edit.ts`, `edit-diff.ts`): `splitBom`, `normalizeToLF`, then `applyReplacementsToOriginal` splices into the original text "so untouched lines keep their line endings". A lone CR counts as a line ending only in files without any LF.
- **Concurrency:** `file-mutation-queue.ts` serialises mutations per `realpath` key; different files run in parallel.
- **Caps** (`truncate.ts`): `DEFAULT_MAX_LINES = 2000`, `DEFAULT_MAX_BYTES = 50 * 1024`, `GREP_MAX_LINE_LENGTH = 500`. `find` default limit 1000, `grep` 100 (`find.ts`, `grep.ts`). Oversize first line yields a hint to use `sed -n 'Np' | head -c`.
- **Images** (`read.ts`, `utils/image-resize-core.ts`): MIME sniffed from file content, resized to max 2000x2000 and 4.5 MB base64 ("headroom below Anthropic's 5MB limit").
- **Prompt guidance** (`read.ts`, `write.ts`, `edit.ts`): "Use read to examine files instead of cat or sed." / "Use write only for new files or complete rewrites." / "Use edit for targeted changes. Batch changes to one file in a single call."
- **Guards not found:** no read-before-edit tracking, no mtime check, no cwd confinement (`resolveToCwd` expands `~`/`@`), no undo, no permission prompt. I read `edit.ts`, `write.ts`, `path-utils.ts`, `file-mutation-queue.ts` fully; I did not read `utils/paths.ts`, so confinement there is unverified.
- `packages/agent` is the generic agent loop, not a file-tool package; I did not find file guards there.

### 3.2 omp / oh-my-pi (can1357/oh-my-pi) - MIT
Correct repo: https://github.com/can1357/oh-my-pi (LICENSE lists Mario Zechner 2025 and Can Bolük 2025-2026; it is a fork of pi). Edit engine is Rust (`crates/edit`), tool glue is TypeScript (`packages/coding-agent/src/tools`, `src/edit`).

**Verification of the "hashline" claim.** Verified, with a correction:
- README section "11 - Hashline: edit by content hash": "Edit a stale file and the anchors diverge — we reject the patch before it corrupts anything." (`README.md`).
- Original design (blog, https://stencil.so/blog/the-harness-problem, redirected from blog.can.ac): every line returned as `1:a3|function hello() {`, with a 2-3 char content hash per line.
- **Current code is different.** `crates/edit/src/modes/hashline/format.rs` defines `HL_FILE_HASH_LENGTH = 4` and header `[PATH#TAG]` with `PUT`, `CUT`, `REM`, `MV`, ranges `N.=M`, gaps `<N`/`>N`, block locator `N*`, and registers `@name`. So the tag is a **file-level 4-hex snapshot**, and lines are addressed by **numbers from that snapshot**. Prompt (`crates/edit/prompts/hashline.md`): "`TAG` required 4-hex snapshot from latest `read`/`search`. Numbers: original `LINE:TEXT`, never hunk-shifted."
- Edit tool input is a single string `{ input: string }` holding this DSL (`packages/coding-agent/src/edit/schemas.ts`, `hashlineEditParamsSchema`), not a JSON object of edits.
- Default mode: `edit.mode` default `"hashline"` (`packages/coding-agent/src/edit/settings.ts`). Other modes: `apply_patch`, `patch`, `replace`, `sloppy`, `magic`, `none` (removes edit tool, enables bash).

**Guard logic found:**
- *Unseen-line rejection:* `crates/edit/src/modes/hashline/messages.rs` (`unseen_lines_message`): "Editing lines not read (partial range or collapsed summary) mangles files." Edits anchored to lines the cited read never showed are refused, or the lines are revealed inline for a retry.
- *Stale tag recovery:* `modes/hashline/recovery.rs` and `messages.rs` `RECOVERY_*` warnings. If the tag is stale, the engine tries a previous snapshot or remaps anchors to unchanged lines. It rejects a remap when the enclosing syntactic constructs differ ("the edit lands in the wrong block while every positional check passes").
- *Racy stamps:* `tools/racy-stamp.ts` `RACY_STAMP_WINDOW_MS = 2_000`, git's racy-clean rule, so a same-size rewrite within one timestamp granule is not trusted by stat alone.
- *Prompt rules* (`hashline.md`): "stale tag/surprise → STOP, re-read." and "NEVER restyle unrelated code."
- *Generated-file guard:* `tools/auto-generated-guard.ts` `assertEditableFile` throws when the native detector flags the file (setting `cfgEditBlockAutoGenerated`).
- *Write guards:* `tools/write.ts` refuses to overwrite with "an incomplete read projection" (content ending in an omp truncation or column-cap notice), preserves the replaced file's CRLF and BOM ("Models write LF text, so without this replacing a CRLF file rewrites every line and drops its BOM"), and refuses writing over a live SQLite DB.
- *Special files:* `crates/edit/src/files.rs` `special_file_kind` refuses non-regular files.
- *Path policy:* `crates/edit/src/path_policy.rs` resolves against session cwd, canonicalises through symlinks to the deepest existing ancestor, refuses URI-shaped targets it cannot address; `enforce_write` is called per op. I did not read the full enforcement rules.
- *Approval:* `docs/approval-mode.md`: tiers `read`/`write`/`exec`; modes `always-ask`, `always-ask-cached`, `write`, `yolo` (default). Unknown tools default to `exec`; MCP tools are `write`.
- *Undo:* `tools/checkpoint.ts` with `rewind` (conversation-level checkpoint, not a file snapshot as far as I read).
- *Read:* path-suffix selectors (`file:50-200`), "Put line ranges in `path`, never a separate range/offset/limit parameter" (`prompts/tools/read.md`). `write.md` begins "SHOULD `edit` existing files; `write` for required new files or whole-file replacement."
- *Fuzzy:* `crates/edit/src/fuzzy.rs` (1840 lines) for patch/replace modes; I did not read it.

**Benchmark** (omp author, https://stencil.so/blog/the-harness-problem; harness in `packages/typescript-edit-benchmark`): 16 models, 3 runs x 180 tasks, mutated React files, tools read/edit/write. Quoted result: "patch is the worst format for nearly every model, hashline matches or beats replace for most". Grok Code Fast 1 went 6.7% to 68.3%. Blog table: Grok 4 patch failure rate 50.7%, GLM-4.7 46.2%. Reading the blog's table as hashline minus patch / minus replace (my reading; the columns are unlabelled in the extracted text), four models show a negative delta against replace: Grok 4 Fast -0.4, Qwen Turbo -1.7, GPT-5.2 Codex -0.4, DeepSeek V3.2 -8.3. DeepSeek also trails patch by 5. The blog says hashline beats patch for 14 of 16 models. Caveats: self-published, mechanical bug-revert tasks, single codebase, no independent replication that I found. The `typescript-edit-benchmark/fixtures.tar.gz` ships in the repo, so it could be re-run.

### 3.3 openclaude - what it is
There are many forks. The original is https://github.com/Gitlawb/openclaude. Its README: "OpenClaude originated from the Claude Code codebase" and "MIT for OpenClaude contributors' modifications; the derived Claude Code remains Anthropic's". A common fork (https://github.com/mahdertesf/openclaude) states it is "a fork of the Claude Code source leak (exposed via npm source maps on March 31, 2026)" and "provided for educational and research purposes".
- Its file tools are Claude Code's, with a provider shim added. The Claude Code tool design is covered in the other report.
- **I did not clone or read it.** The base is leaked proprietary code; reading it for ideas is not needed and carries legal risk for a project with a strict licensing rule. Recommendation: do not use openclaude as a reference or copy source.

### 3.4 OpenCode (sst/opencode, now anomalyco/opencode) - MIT
Two states of the code matter. Both cited.
- **Current `dev` tree** (`packages/core/src/tool/plugin/edit.ts`, `write.ts`, `read.ts`; `packages/core/src/tool/read-filesystem.ts`).
  - edit input: `{ path, oldString, newString, replaceAll? }`. Rejections: identical strings ("No changes to apply: oldString and newString are identical."), empty `oldString` ("Use write to create or overwrite a file."), 0 matches, >1 match without `replaceAll`, no-op result.
  - Match tiers: exact; Unicode quote/dash/space normalised; trailing-whitespace line match. Tool text: "If there is no exact match, the edit retries while ignoring typographic quote, dash, and space variants, then trailing whitespace on each line."
  - Miss hint (`missHint`): if `newString` is already in the file, says the edit "may already be applied"; else shows up to 12 closest lines numbered like Read output. Only shown if read permission already allows reading the file.
  - Line endings: matches against an LF view, maps offsets back, reuses each original line's ending via LCS alignment (`withRegionEndings`). Endings-only edits apply to exact bytes.
  - Permission: `fileWrite.authorize` with a diff preview; outside paths need a separate `external_directory` approval (header comment of `edit.ts`). BOM preserved (`writeTextPreservingBom`). Formatter runs after write.
  - `// TODO: Add snapshots / undo after design exists.` Present in `edit.ts` and `write.ts`.
  - read caps (`read-filesystem.ts`): `MAX_READ_LINES = 2_000`, `MAX_READ_BYTES = 50 * 1024`, `MAX_MEDIA_INGEST_BYTES = 20 * 1024 * 1024`, `MAX_LINE_LENGTH = 2_000`; binary files error "Cannot read binary file".
  - **No read-before-edit tracking found in this tree.**
- **v1.2.0** (https://raw.githubusercontent.com/sst/opencode/v1.2.0/packages/opencode/src/file/time.ts, `tool/edit.ts`, `tool/write.ts`):
  - `FileTime.assert`: "You must read file ... before overwriting it. Use the Read tool first", then compares file mtime with the stored read time and errors "has been modified since it was last read". Per-file `withLock`. `OPENCODE_DISABLE_FILETIME_CHECK` flag disables it.
  - `edit.ts` cascade: `SimpleReplacer`, `LineTrimmedReplacer`, `BlockAnchorReplacer`, `WhitespaceNormalizedReplacer`, `IndentationFlexibleReplacer`, `EscapeNormalizedReplacer`, `TrimmedBoundaryReplacer`, `ContextAwareReplacer`, `MultiOccurrenceReplacer`. `SINGLE_CANDIDATE_SIMILARITY_THRESHOLD = 0.0`, `MULTIPLE_CANDIDATES_SIMILARITY_THRESHOLD = 0.3`.
  - Tool text (`edit.txt`): "You must use your `Read` tool at least once in the conversation before editing. This tool will error if you attempt an edit without reading the file."
  - The later rewrite dropped this cascade to three lossless tiers and dropped the mtime check. I did not find a changelog entry stating why.
- **Kilo Code** (https://github.com/Kilo-Org/kilocode, `packages/opencode/src/tool/edit.ts`) keeps the cascade but sets both similarity thresholds to `0.65` (was 0.0 / 0.3 upstream in v1.2.0). That is a concrete sign the near-zero block-anchor threshold was too loose. No read-before-edit guard found there either. It adds `assertMutablePath` (protects its agent-manager files).

### 3.5 Codex CLI (openai/codex) - Apache-2.0
Source: `codex-rs/` (https://github.com/openai/codex/tree/main/codex-rs).
- **Tools:** edits only through `apply_patch`, a freeform (non-JSON) tool with a Lark grammar (`core/assets/tools/apply_patch.lark`, spec in `core/src/tools/handlers/apply_patch_spec.rs`: "This is a FREEFORM tool, so do not wrap the patch in JSON."). Reading uses the shell. `view_image` takes `{ path, detail? }` (`view_image_spec.rs`).
- **Patch format** (`apply-patch/src/parser.rs`, `crates/edit/prompts/apply_patch.md` in omp mirrors it): `*** Begin Patch`, `*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:`, `@@` hunks with ` `, `-`, `+` lines, `*** End Patch`.
- **Matching** (`apply-patch/src/seek_sequence.rs`): four passes of decreasing strictness: exact, rstrip, trim both sides, then Unicode punctuation normalisation. Empty pattern is a no-op; pattern longer than file returns None (earlier panic fixed).
- **Line endings** (`apply-patch/src/text_file.rs`): each line keeps its own ending; inserted lines use the file's first ending; `preferred_ending` defaults LF.
- **Safety:** `core/src/safety.rs` `assess_patch_safety` checks patch targets against writable roots and the sandbox policy and asks for approval otherwise. Applied results return an `AppliedPatchDelta` (list of changes, `is_exact`) (`apply-patch/src/lib.rs`).
- **Prompt rules** (`protocol/src/prompts/base_instructions/default.md`): "Use the `apply_patch` tool to edit files (NEVER try `applypatch` or `apply-patch`...)"; "Do not waste tokens by re-reading files after calling `apply_patch`"; "Do not use python scripts to attempt to output larger chunks of a file."
- **Not found:** read-before-edit, mtime staleness.
- The omp blog notes patch failures rise for models that are not trained on this format; Codex relies on its own models being trained on it. That is the key caveat for borrowing it.

### 3.6 Gemini CLI (google-gemini/gemini-cli) - Apache-2.0
Source: `packages/core/src/tools/` (https://github.com/google-gemini/gemini-cli/tree/main/packages/core/src/tools).
- **Tools:** `read-file.ts`, `read-many-files.ts`, `write-file.ts`, `edit.ts` (tool name `replace`), `glob.ts`, `grep.ts`/`ripGrep.ts`, `ls.ts`.
- **replace schema** (`definitions/model-family-sets/gemini-3.ts`): `file_path`, `instruction`, `old_string`, `new_string`, `allow_multiple?`. Description: "expects to find and replace exactly ONE occurrence"; "Do not use omission placeholders like '(rest of methods ...)', '...', or 'unchanged code'".
- **Strategies** (`edit.ts`): `strategy?: 'exact' | 'flexible' | 'regex' | 'fuzzy'`; `FUZZY_MATCH_THRESHOLD = 0.1` (10% weighted difference), `WHITESPACE_PENALTY_FACTOR = 0.1`. `getFuzzyMatchFeedback` tells the model when fuzzy was used. On failure, `utils/llm-edit-fixer.ts` asks an LLM to correct the edit, once (`FixLLMEditWithInstruction`), and re-reads the file if it changed in the meantime.
- **Omission detection:** `omissionPlaceholderDetector.ts` is used in `write-file.ts` ("`content` contains an omission placeholder ... Provide complete file content.") and `edit.ts`.
- **Path access:** `config.validatePathAccess(path, 'read'|'write')` (`config/config.ts`) is called in read, write and edit tools; defaults to `'write'` "for safety".
- **Caps** (`utils/constants.ts`): `DEFAULT_MAX_LINES_TEXT_FILE = 2000`, `MAX_LINE_LENGTH_TEXT_FILE = 2000`, `MAX_FILE_SIZE_MB = 20`. read tool text says "you MUST use 'start_line' and 'end_line' for targeted, surgical reads" and that hitting the limits "is considered token-inefficient".
- **Encoding:** `utils/fileUtils.ts` `detectBOM` handles UTF-8/16/32; binary by `isbinaryfile`. `restoreTrailingNewline` in `edit.ts`.
- **Read-before-edit:** description only; legacy text: "Always use the read_file tool to examine the file's current content before attempting a text replacement."

### 3.7 Cline (cline/cline) - Apache-2.0
The repo is now an SDK monorepo. Tool code: `sdk/packages/core/src/extensions/tools/` (`definitions.ts`, `executors/editor.ts`, `executors/file-read.ts`, `executors/apply-patch.ts`, `executors/output-limits.ts`, `executors/line-endings.ts`). The older `replace_in_file` SEARCH/REPLACE tool is still named in `apps/vscode`.
- **editor** (`definitions.ts`): "An editor for controlled filesystem edits ... Provide `insert_line` ... Otherwise, the tool replaces `old_text` with `new_text`, or creates the file". `retryable: false` ("Editing operations are stateful and should not auto-retry"). Errors: "text not found", "multiple occurrences of text found" (`executors/editor.ts`). `$` sequences in new text are inserted literally via a replacer function.
- **Confinement:** `resolveFilePath(cwd, inputPath, restrictToCwd)` throws "Path must stay within cwd" only for relative inputs; the comment says "Absolute paths are accepted directly".
- **EOL:** comment: readline reads strip `\r`, so models emit LF; edits are normalised to the file's EOL, or "they create mixed line endings and break subsequent exact-match replacements."
- **Read** (`definitions.ts`, `output-limits.ts`): `read_files` takes absolute paths and optional inclusive `start_line/end_line` per entry; `MAX_READ_LINES = 2_000`, `MAX_LINE_CHARS = 2_000`, `MAX_READ_OUTPUT_CHARS = 48_000`; default file size cap 10 MB; "Binary files that are not image and large files are not supported." The header comment gives the reason for character caps: every returned character "is re-sent to the model on each subsequent request, so oversized outputs cost quadratically".
- **Not found:** read-before-edit tracking, undo in the SDK editor.

### 3.8 Roo Code (RooCodeInc/Roo-Code) - Apache-2.0
Source: `src/core/tools/` (`ApplyDiffTool.ts`, `WriteToFileTool.ts`, `ReadFileTool.ts`, `EditTool.ts`, `SearchReplaceTool.ts`, `ToolRepetitionDetector.ts`), `src/core/diff/strategies/multi-search-replace.ts`, `src/core/protect/RooProtectedController.ts`.
- **apply_diff:** SEARCH/REPLACE blocks; fuzzy match by Levenshtein similarity, `fuzzyThreshold` default `1.0` (exact), `BUFFER_LINES = 40`. Failure message includes similarity score, required threshold and the tip "Use the read_file tool to get the latest content of the file before attempting to use the apply_diff tool again".
- **Protection:** `.rooignore` validation on read/write (`rooIgnoreController.validateAccess`); `RooProtectedController` PROTECTED_PATTERNS include `.rooignore`, `.roomodes`, `.roorules*`, `.clinerules*`, `.roo/**`, `.vscode/**`, `*.code-workspace`, `AGENTS.md` and force an approval prompt even under auto-approve.
- **Loop breaker:** `ToolRepetitionDetector(limit = 3)` stops identical consecutive tool calls.
- **Read:** `DEFAULT_LINE_LIMIT = 2000`, `MAX_LINE_LENGTH = 2000` (`core/prompts/tools/native-tools/read_file.ts`); image size caps `DEFAULT_MAX_IMAGE_FILE_SIZE_MB`, `DEFAULT_MAX_TOTAL_IMAGE_SIZE_MB`.
- **Outside-workspace:** `isPathOutsideWorkspace` marks the approval prompt.

### 3.9 Goose (block/goose) - Apache-2.0
Source: `crates/goose/src/agents/platform_extensions/developer/` (`edit.rs`, `mod.rs`, `image.rs`, `tree.rs`, `shell.rs`).
- **Tools:** `write`, `edit`, `shell`, `tree`, `read_image` (`mod.rs` test asserts exactly this list). There is **no read-file tool**; reading goes through `shell` and `tree`.
- **edit** `{ path, before, after }`: "The before text must match exactly and uniquely. Use empty after text to delete." (`mod.rs`). 0 matches returns "No match found" plus a "Did you mean" hint and a 20-line file preview (`NO_MATCH_PREVIEW_LINES`); >1 matches lists the first two with line numbers; identical text is rejected.
- **write:** `fs::write` directly, creates parents, reports "Created"/"Wrote" and a line count. No staleness, no BOM or encoding handling (`read_to_string`).
- **Paths:** `resolve_path` joins relative paths to the working dir and passes absolute paths unchanged (`edit.rs`).
- **Images:** `MAX_IMAGE_BYTES = 20 * 1024 * 1024`; formats PNG, JPEG, GIF, WebP (`image.rs`).

### 3.10 Crush (charmbracelet/crush) - FSL-1.1-MIT
Source: `internal/agent/tools/` (`edit.go`, `edit.md`, `edit_whitespace.go`, `multiedit.go`, `write.go`, `view.go`) and `internal/filetracker`. Licence `LICENSE.md`: Functional Source License 1.1 with MIT future licence. It is source-available, not OSI open source; do not take code.
- **Read-before-edit (code):** `edit.go`: "you must read the file before editing it. Use the View tool first"; `edit.go`/`write.go` compare `fileInfo.ModTime().Truncate(time.Second)` to `filetracker.LastReadTime`, and error "has been modified since it was last read". After a successful edit/write it calls `RecordRead` again so the next edit passes.
- **Whitespace tolerance with disclosure:** `edit_whitespace.go` re-indents `new_string` and appends `whitespaceCorrectedNote` ("old_string did not match exactly ... Verify the result."). Tool text (`edit.md`): "the response says when this happened, so verify the result."
- **Steering to structured tools:** `edit.md`: "For whole-function/method/type replacements prefer `lsp_replace_symbol`... For renames prefer `lsp_rename`... For large edits use write."
- **view:** `MaxViewSize = 200 * 1024`, `DefaultReadLimit = 200`, `MaxLineLength = 2000` (`view.go`).
- **Other:** `multiedit` (sequential edits to one file), permission service with diff, `history` package for file versions.

### 3.11 Continue (continuedev/continue) - Apache-2.0
Source: `core/tools/definitions/*.ts`, `core/tools/implementations/readFile.ts`, `core/edit/searchAndReplace/`, `core/indexing/ignore.ts`.
- **Two edit tools:** `edit_existing_file` takes `{ filepath, changes }` where `changes` may use "`// ... existing code ...`" placeholders and is merged by a model (`editFile.ts`); `single_find_and_replace` takes `{ filepath, old_string, new_string, replace_all? }` (`singleFindAndReplace.ts`).
- **Prompt rules** (`singleFindAndReplace.ts`): "ALWAYS use the `read_file` tool just before making edits, to understand the file's up-to-date contents and context. The user can also edit the file while you are working with it." Also "This tool CANNOT be called in parallel with any other tools, including itself" (`NO_PARALLEL_TOOL_CALLING_INSTRUCTION`).
- **Match strategies** (`findSearchMatch.ts`): exactMatch, trimmedMatch, caseInsensitiveMatch, whitespaceIgnoredMatch; the Jaro-Winkler fuzzy strategy is commented out with a TODO about a bug.
- **Guards:** `throwIfFileIsSecurityConcern` ("Reading or Editing X is not allowed because it is a security concern") with `DEFAULT_SECURITY_IGNORE_FILETYPES` (`*.env`, `.env*`, `*.key`, `*.pem`, `config.json`, ...). `throwIfFileExceedsHalfOfContext` rejects a file whose token count exceeds half of the model's context.
- **Permissions:** `defaultToolPolicy: "allowedWithPermission"`.

---

## 4. Edit strategies and evidence of error rates

| Strategy | Used by | What fails | Evidence |
|---|---|---|---|
| Whole-file rewrite (`write`) | everyone as fallback; Cursor per omp blog | Truncation ("lazy" code), big token cost, silent loss of content | Aider: lazy comments on 12 of 89 refactor tasks with search/replace vs 4 with unified diff, GPT-4 Turbo (https://aider.chat/docs/unified-diffs.html). Gemini and omp add explicit rejections of placeholders and truncated reads. |
| Exact string replace | Pi, OpenCode, Gemini, Cline, Goose, Crush, Continue, Claude Code | "String not found" retry loops, whitespace errors, non-unique matches | omp blog: model must "reproduce every character perfectly"; Diff-XYZ (JetBrains, https://arxiv.org/abs/2510.12487): search-replace "performs best for larger models across most tasks". |
| Exact replace + lossless normalisation tiers | Pi, OpenCode dev, Codex seek_sequence | Rare mismatch on look-alike text | No published rates found. Lossless tiers (quotes, dashes, trailing whitespace) cannot select a different region than exact would, unless the normalised text is ambiguous (they still check uniqueness). |
| Fuzzy / similarity match | Roo (opt-in), Gemini (10%), OpenCode v1.2 cascade, Aider | Edits land in the wrong block | Aider: with flexible patching disabled, "a 9X increase in editing errors" (same page). Kilo raised OpenCode's block-anchor threshold from 0.0 to 0.65 (code diff, `edit.ts`). No wrong-block rate published for any agent. |
| Unified diff / apply_patch | Codex, Aider, omp `patch`/`apply_patch` | Models not trained on the grammar | omp blog: "patch is the worst format for nearly every model"; Grok 4 patch failure rate 50.7%, GLM-4.7 46.2%. Aider: GPT-4 Turbo 26% (search/replace) to 59% (unified diff) on its laziness benchmark, with GPT-3.5 at 19% because "it couldn't reliably produce valid diffs". |
| Line-range edit | Cline `insert_line`, omp gaps | Line numbers drift after earlier edits | Aider's page lists "brittle specifiers like line numbers" as a design hazard. omp mitigates by numbering from the tagged snapshot ("never hunk-shifted") and rejecting stale tags. |
| Hash- or snapshot-anchored (hashline) | omp | Needs model to copy tags; custom format | omp blog: hashline beats patch for 14 of 16 models and equals or beats replace for most; Grok 4 Fast output tokens down 61%. Four models show a small or negative delta against replace (see 3.2). Self-published; not replicated. |
| Model-merged "apply" | Continue `edit_existing_file`, Cursor, Gemini edit fixer | Second LLM adds cost and its own errors | omp blog quote about Cursor, secondhand: "fully rewriting the full file outperforms aider-like diffs for files under 400 lines." |

Reading of the evidence: format effects are large for weak or untrained models and small for frontier models. Mokinjay will run arbitrary configured models (including custom endpoints), so it is the weak-model regime that matters. A format familiar to all models (exact replace) with strict, informative failure is the lowest-risk baseline; hashline is the best-evidenced upgrade, at the cost of a bespoke DSL.

---

## 5. Patterns that recur across most agents

1. **Three-tool core:** read (paged), exact edit (unique match or explicit replace-all), write (new or full rewrite). Tool text steers write to "new files or complete rewrites" (pi, OpenCode, Gemini, omp, Crush).
2. **Uniqueness is mandatory:** all exact-replace agents fail on multiple matches and point to "add more context" or an explicit flag (pi, OpenCode, Gemini, Cline, Goose, Continue).
3. **Reject no-ops:** identical old/new, or result equals source (pi, OpenCode, Goose, Gemini).
4. **Hard caps with a continuation hint:** 2000 lines is near-universal (pi, OpenCode, Gemini, Roo, Cline); bytes 48-50 KB for tool output (pi, OpenCode, Cline); 2000 chars per line (OpenCode, Gemini, Roo, Cline, Crush); the notice tells the model the next offset.
5. **Errors that teach:** closest-lines hint (OpenCode, Goose "Did you mean", Roo similarity report), "already applied?" check (OpenCode).
6. **Lossless normalisation, not guessing:** quotes, dashes, NBSP, trailing whitespace (pi, OpenCode, Codex). Fuzzier matching is either opt-in (Roo), thresholded (Gemini 10%), or being tightened (Kilo 0.65).
7. **Line-ending and BOM handling:** match against an LF view and put each line's original ending back (pi, OpenCode, Codex, Cline, omp).
8. **Per-file serialisation of mutations:** pi `file-mutation-queue.ts`, OpenCode `withLock`, omp `file-mutation-queue.ts`.
9. **Write-then-show-diff:** diff in the tool result or approval prompt (pi, OpenCode, Cline, Gemini, Crush).
10. **Read-before-edit exists as description in most, and as code in few** (Crush, OpenCode v1.2, omp via tags). The code version always pairs with a staleness check (mtime or hash).
11. **Confinement is delegated:** to OS sandbox (Codex), approval prompts (OpenCode, Roo, omp, Crush), or nothing (pi, Goose, Cline absolute paths).
12. **Prompt guidance names the right tool:** "Use read to examine files instead of cat or sed" (pi); "prefer `lsp_replace_symbol`" (Crush); "use `rg`" (Codex); "NEVER use edit to fix indentation ... Formatting is a single command run once at the end" (omp `prompts/tools` edit text in `crates/edit/prompts/patch.md`).

---

## 6. Guard behaviours most worth copying (as ideas)

1. **Enforce read-before-modify in code, keyed to content not just mtime.** Record a per-session `{path -> content hash, mtime, size}` on every `read`; require it for `edit` and for `write` over an existing file; error with the exact reason ("not read" vs "changed since read") and re-record after each successful write so chained edits work (Crush `edit.go`, OpenCode v1.2 `file/time.ts`). Use a hash, because omp's `RACY_STAMP_WINDOW_MS = 2_000` shows mtime is unreliable for same-size rewrites inside a timestamp granule.
2. **Unique exact match, explicit `replace_all`, reject no-ops, and return a diagnostic on failure.** On 0 matches return the closest numbered lines and an "already applied?" check; on many matches return the first line numbers (OpenCode `missHint`, Goose `string_replace`).
3. **Lossless normalisation only, and say when used.** Allow quote/dash/space/trailing-whitespace/CRLF equivalence; no similarity-scored block matching. If a normalised match is used, tell the model (Crush `whitespaceCorrectedNote`, Gemini `getFuzzyMatchFeedback`). Evidence for caution: Kilo's threshold change 0.0 to 0.65.
4. **Hard, documented read caps with paging and a continuation hint**, including a per-line cap, and a refusal to `write` content that ends in the tool's own truncation notice (omp `write.ts`: "Refusing to overwrite ... with an incomplete read projection"). This directly addresses "writes a file it never fully read".
5. **Preserve BOM, line endings and trailing newline; refuse non-UTF-8 and binary files for text edit.** Match on an LF view and splice into the original (pi `edit.ts`, OpenCode `withRegionEndings`, omp `write.ts`, Gemini `restoreTrailingNewline`).
6. **Detect lazy placeholders in write/edit content** ("rest of code", `...`, "unchanged code") and reject (Gemini `omissionPlaceholderDetector.ts`). Aider's laziness benchmark shows this is a real failure mode in weaker models.
7. **Serialise mutations per file and compute the diff before writing** (pi `file-mutation-queue.ts`, `edit.ts`), so parallel tool calls in one turn cannot interleave, and a diff failure cannot follow a write.
8. **Refuse special and sensitive targets:** non-regular files (omp `special_file_kind`), generated files (omp `auto-generated-guard.ts`), secrets and key files (Continue `DEFAULT_SECURITY_IGNORE_FILETYPES`), and agent config files (Roo `RooProtectedController`). In Mokinjay this maps to the container's mounted read-only library files and the output directory.

Honourable mention: an identical-call loop breaker (Roo `ToolRepetitionDetector`, limit 3) and Mokinjay's existing `ToolFailureLimitMiddleware` already cover the same ground; check overlap before adding.

---

## 7. Open choices for the owner

1. **Edit format:** (a) exact replace with multi-edit (pi-style), lowest risk and widely trained; (b) hashline-style snapshot + line anchors (omp), best evidence for weak models, needs a custom DSL and a stable read output; (c) patch envelope (Codex), worst evidence for non-OpenAI models. The evidence favours (a) now, with (b) as a later experiment. Decision needed.
2. **Staleness basis:** mtime, content hash, or both. Content hash is more robust; mtime is cheaper. Note that files in the sandbox are written only by the agent's own code and tools, so a staleness hit usually means the model's own Python or shell changed the file.
3. **Is read-before-write mandatory for all existing files, or only for `edit`?** Crush and OpenCode v1.2 require it for both; pi does not require it at all.
4. **How does `write` to an existing file behave?** Reject unless read, reject unless full file was read, or allow with a diff. omp's "incomplete read projection" rule gives a middle path.
5. **Normalisation limits:** accept only the lossless tiers (pi, OpenCode dev) or add whitespace-insensitive and re-indent matching (Crush). The latter helps weak models and adds risk.
6. **Caps:** 2000 lines / 50 KB / 2000 chars per line are the common values. Mokinjay's context budgets vary by model; Continue's "file larger than half the context is refused" is a model-aware alternative.
7. **Binary and office formats:** refuse (OpenCode, Cline), or extract text (omp: PDF, DOCX, XLSX, SQLite). The owner's goal of "common files" suggests extractors for CSV/XLSX/DOCX/PDF read paths, with edit limited to text and an explicit "no edit for binary" error.
8. **Images:** a separate `view_image`-style tool (Codex, Goose) versus images inside `read` (pi, omp, OpenCode). Pi resizes to 2000x2000 / 4.5 MB base64; Goose caps at 20 MB. This ties into the model image-support flag the owner described.
9. **Undo:** none (pi, OpenCode dev TODO), conversation checkpoints (omp), or file history (Crush). Inside a throwaway sandbox, a per-run pre-image copy for each edited file could be enough; not evidenced in these agents.
10. **Path rules inside the container:** since the container is already isolated, decide which directories are writable, which are read-only (library files), and whether symlinks are followed (omp resolves to the deepest existing ancestor).
11. **Approval prompts:** none apply to API-driven agents; the Playground could show diffs after the fact. Treat as out of scope unless the owner wants it.

---

## 8. Limits of this research

- Clones were shallow HEAD snapshots; behaviour at other versions differs (OpenCode changed materially between v1.2.0 and `dev`).
- I read tool code for edit/write/read in each agent. I did not read: omp `fuzzy.rs`, `patch.rs`, and the full `path_policy.rs`; pi `utils/paths.ts`; Codex `safety.rs` beyond the signatures; Roo `EditTool.ts`/`SearchReplaceTool.ts`; Cline `apply-patch.ts`; Continue's `multiEdit` internals. Rows marked "?" or "N found" mean I did not find it in what I read, not that it is absent from the product.
- Benchmarks are secondhand or vendor-published; nothing was re-run.
- Claude Code, Anthropic/OpenAI tools, SWE-agent, OpenHands, Aider, deepagents and MCP filesystem are in the other report. Aider evidence here comes only from https://aider.chat/docs/unified-diffs.html.

## 9. Sources (primary)
- https://github.com/badlogic/pi-mono (packages/coding-agent/src/core/tools)
- https://github.com/can1357/oh-my-pi (crates/edit, packages/coding-agent/src/{edit,tools}, docs/approval-mode.md, packages/typescript-edit-benchmark)
- https://stencil.so/blog/the-harness-problem (omp author's benchmark; blog.can.ac redirects here)
- https://github.com/sst/opencode and v1.2.0 raw files under https://raw.githubusercontent.com/sst/opencode/v1.2.0/packages/opencode/src/
- https://github.com/Kilo-Org/kilocode (packages/opencode/src/tool/edit.ts)
- https://github.com/openai/codex (codex-rs/apply-patch, core/src/tools/handlers, core/src/safety.rs)
- https://github.com/google-gemini/gemini-cli (packages/core/src/tools, utils)
- https://github.com/cline/cline (sdk/packages/core/src/extensions/tools)
- https://github.com/RooCodeInc/Roo-Code (src/core/tools, src/core/diff, src/core/protect)
- https://github.com/block/goose (crates/goose/src/agents/platform_extensions/developer)
- https://github.com/charmbracelet/crush (internal/agent/tools, internal/filetracker)
- https://github.com/continuedev/continue (core/tools, core/edit/searchAndReplace, core/indexing/ignore.ts)
- https://github.com/Gitlawb/openclaude and https://github.com/mahdertesf/openclaude (README only)
- https://aider.chat/docs/unified-diffs.html ; https://arxiv.org/abs/2510.12487 (Diff-XYZ)

## 10. Cleanup record
Deleted after research: `/tmp/oss-agents/` and everything under it. That was the 11 shallow clones (cline, codex, continue, crush, gemini-cli, goose, kilocode, oh-my-pi, opencode, pi-mono, Roo-Code) and `/tmp/oss-agents/_raw` (raw OpenCode v1.2.0 files I downloaded with curl). Verified the directory no longer exists. Nothing else was created outside the Mokinjay repo. The only file written inside the repo is this report under `.agents/`; no tracked file was edited.
