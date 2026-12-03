# Review (revision 2): instruction packs (area c) spec and plan

Reviewed: `docs/superpowers/specs/2026-11-26-file-handling-instruction-packs-spec.md` and `docs/superpowers/plans/2026-11-26-file-handling-instruction-packs.md`, after the author's revision.
Against: design Area (c), §5, §9, §10.3; decision log (Deferred, Not chosen, choice 6); `brief.md`; worktree code at `3423ead` (clean).

Verdict: **APPROVED** (0 HIGH, 0 MEDIUM, 2 NIT).

## Previous findings (revision 1)

| # | Sev | Status | Evidence |
|---|---|---|---|
| 1 | MEDIUM | Closed | Spec R4 and edge case 1 now use `Annotated[str, BeforeValidator(_coerce_format)]`, keep `required == ["format"]`, and state an omitted argument is still a validation error. Plan Task 8 adds `test_non_string_format_is_text_not_error` for `None`, `5`, `["xlsx"]`. |
| 2 | MEDIUM | Closed | Marker is now `a # sign`, the pptx wording is "written without a # sign", and Task 2 says markers match lower-cased rendered text and are checked against the draft before the green run. I rechecked every marker list against the prescribed wording: all match. |
| 3 | MEDIUM | Closed | Task 11 adds `test_pptx_add_picture_emf_behaviour` (accepted, `image/x-wmf`); the pack wording is "EMF accepted but labelled as WMF". |
| 4 | NIT | Closed | Spec R1 `get_guide` formula now equals the plan's. |
| 5 | NIT | Closed | `PACK_NAMES` list defined in Task 2, each pack task appends; assertion defined. |
| 6 | NIT | Closed | Task 0 Steps 1, 3, 4 have the dirty-tree stop and the "not verified, packs original" path; the docx line reads "to be verified by Task 11" until Task 12. |
| 7 | NIT | Closed | Task 7 asserts the `reportlab==` pin is at least 5.1.0. |
| 8 | NIT | Closed | Merged-cell and docx-header docker tests added to Task 11 and spec §6. |

## New findings

1. **NIT. Plan self-review says the spec's docker list is extended by three tests (`test_xlsx_text_starting_with_equals_can_be_stored_as_text`, `test_pptx_add_picture_rejects_svg`, `test_scanned_pdf_has_no_text_layer`).** The revised spec §6 already lists all three, so the note is stale. Fix: delete that parenthesis from the self-review. No behaviour effect.
2. **NIT. Spec §6 names `test_get_guide_is_case_insensitive`; plan Task 1 merges it into `test_get_guide_is_pack_then_common_and_case_insensitive`.** Fix: use one name in both documents. No coverage is lost.

## Coverage against the design, log and brief

| Requirement | Where covered |
|---|---|
| Five packs in `services/file_guides/`, read from disk per call, none in the database | R1; Tasks 1 to 6; `test_packs_are_read_from_disk_each_call` |
| `file_format_guide` in `agent_tools.py`, attached with `execute_python` whenever file features attach; unknown format returns the names | R4, R5; Tasks 8, 9 |
| Prompt block and `execute_python` description tell the model to call it | R6; Task 10 (existing tests at `test_file_tools_agent.py` lines 192 and 435 are the ones the plan flips; both exist) |
| `{{office}}` conditional sections; base image never told about office tools | R2; Tasks 1, 3, 4, 5, 7 |
| Pack contents for common, xlsx, docx, pptx, pdf, each pitfall pinned by a marker | R3; Tasks 2 to 6 |
| Licence check before reuse (§9 item 10) as a recorded task | R7; Task 0 |
| Pitfalls checked against pinned libraries (design test strategy); docx comments correction | Task 11; Task 0 Step 4 |
| Steering updates, state only | R8; Task 12 |
| `/v1`, API keys, subagents, legacy agents untouched | Global Constraints; R5; Task 9 and 10 regression tests; Task 12 scope check lists the forbidden paths |
| Name reservation (§10.3 choice 2 applied to the new tool) | Task 9; reverses area b's placeholder test, which exists at line 407 |
| Deferred and Not chosen lists | None built: no typed XLSX/DOCX/PPTX edit tools, no audio, video, JSON or DOCX/PPTX preview; no settings, migration, route or frontend change |
| Builder-verifies items as tasks (§9 items 10, pitfalls, pack size) | Tasks 0, 7, 11, 12; §9 item 11 stated as untouched |
| Plan format (header, Global Constraints, Review Focus, exact files, signatures, tests, run and commit steps) | Present; Task 0 has no commit by design (nothing tracked changes) |
| Area d seam | `office` defaults to `False`, no office setting read; area d changes one call |

## Verified Assumptions

- Worktree head `3423ead`, tree clean; image `mokinjay-sandbox:1` exists locally.
- `_attach_file_tools` builds `reserved` from `file_tools`, appends `execute_python` last, and `tools[:] = [*kept, *file_tools]`, so the guide appended after it is last or second to last as Task 9 asserts.
- `RESERVED_TOOL_NAMES` already lists `file_format_guide`. `_tool_kind` returns `tool` for an unknown name, so no frontend change is needed.
- `FILE_PROMPT_READ` contains "execute_python only when no file tool fits. Read a file before you edit it." as the insertion point assumes. `test_sentence_joins_the_file_paragraph` compares against the constant, so it survives the edit.
- `_python_description` has `legacy`, `files` and `persist` branches as described; `legacy` stays byte-identical.
- Other tests that count tools (`test_agent_runtime.py` line 216, the `/v1` regression tests) run without file switches, so the new tool does not enter them.
- The `call` helper in `test_file_tools_agent.py` uses `ainvoke`, so Task 8's tests exercise the validator path; LangChain passes the coerced value to the function.
- The design's "no comments API" claim for python-docx is superseded by the spec's recorded correction. The log does not mention it, so no owner decision is reopened. The `str` argument and `{{^office}}` marker are recorded as build-time calls, which the brief permits.

## Unverified or Wrong Assumptions

- Unverified until Task 11, with a recorded fallback in the plan: python-docx 1.2.0 `add_comment(runs, ...)` parameter order, the reportlab `charToGlyph` attribute name, and the EMF outcome (measured by the author while planning, re-proved by the test).
- Unverified until Task 0: the Anthropic skills licence. Packs stay original either way, so it cannot block.
