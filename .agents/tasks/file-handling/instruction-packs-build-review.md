# Instruction packs (area c): file_format_guide tool and per-format packs

The change adds a `file_format_guide(format)` tool and four Markdown packs (xlsx, docx, pptx, pdf) plus a common pack. A small loader in `services/file_guides/` resolves `{{office}}` and `{{^office}}` sections. The tool attaches next to `execute_python` in file mode only and its name is reserved. One sentence in the file prompt block and in the `files` and `persist` descriptions tells the model to call it. Packs are original wording and every pitfall matches a docker test against the pinned libraries.

Watch for: nothing blocking. Minor and informational items are in the Issues list.

**Verdict**: APPROVED

## High-level view

The loader matches spec R1 and R2. Malformed templates raise `ValueError`, marker lines are stripped, and an inline marker is rejected. Packs are read from disk on every call with no cache.

The tool coerces `None` and non-string values to text, so a bad argument is answered as ordinary text and never counts toward the tool failure limit. It is attached directly after `execute_python` and therefore only where file tools attach. `/v1`, subagents and legacy agents are untouched. The `legacy` description branch is unchanged.

Scope matches the brief. The diff touches no `/v1`, API key, Alembic or frontend file, adds no setting, and deletes nothing. The licence check (Apache 2.0 for the Anthropic document skills) is recorded in the decision log. The packs state their facts in original wording. No secrets were added.

<details>
<summary>Issues (2)</summary>

1. **Office wording is not wired yet (informational)**: `file_format_guide_tool(office=True)` is never used; that is area d's job per the spec seam. Area d must pass the argument and add its test.
2. **xlsx heading names xlsxwriter (possible)**: the coder's pinned-library test passes, so this is only a reminder to keep the heading in step with `docker/sandbox-requirements.txt`.

</details>

<details>
<summary>Details</summary>

## Reserved name and gating

Adding the tool to `file_tools` before `reserved` is computed makes any user, connector or built-in tool named `file_format_guide` skip with the existing warning. This is the reversal the spec calls for. The coder's commit records 12 updated or new tests that failed first, then passed. The `/v1` regression test gained an absence assertion.

## Pack accuracy

The docx pack corrects the design: python-docx 1.2.0 has `add_comment`, pinned by a docker test, and the correction is in the decision log. The EMF and SVG wording matches the observed behaviour (EMF accepted and labelled `image/x-wmf`). The base-only paragraphs avoid naming office tools, and a mutation check in the coder's results confirmed the guard catches a leak.

## Recorded results

Coder-recorded, not re-run: full backend `-m "not docker"` 2307 passed, 21 skipped, 0 failed; schema parity and hygiene 4 passed; docker pitfall file 17 passed. Pack sizes are 1.8 to 2.4k characters against the 9,000 cap.

</details>

<details>
<summary>File map</summary>

- `services/file_guides/__init__.py`: loader, renderer, format normalisation
- `services/file_guides/*.md`: five packs
- `services/agent_tools.py`: guide tool and description sentence
- `services/agent_runtime.py`: attach, prompt sentence
- `unit_tests/test_file_guides.py`, `test_file_guides_docker.py`, `test_file_tools_agent.py`, `test_file_tools_v1_regression.py`: tests
- `.kiro/steering/project-status.md`, `structure.md`: state only

</details>
