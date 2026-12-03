# Review: area (g) model Inputs, spec and plan

Reviewed: `docs/superpowers/specs/2026-11-26-file-handling-model-inputs-spec.md` and `docs/superpowers/plans/2026-11-26-file-handling-model-inputs.md`, against the design (Area (g), §5.1, §9, §10.3), the decision log and the brief. Code read in `.worktrees/file-handling` (branch head `69ad8ce`, Alembic head `b5d1f7a2c9e4`).

Verdict: **APPROVED** (0 HIGH, 0 MEDIUM, 5 NIT). An earlier review of these documents existed (1 MEDIUM, 5 NIT). I re-checked each of its findings against the current text; see "Prior findings" at the end.

## Findings

1. **NIT. Task 10 is large.** It changes types, `applyInputsEdit`, `ModelRow`, `ProviderForm` payload and two toasts, with about twelve tests over seven files in one commit. The plan merged the old Tasks 10 and 11 so that `npm run build` stays green. Fix: keep one commit, but order the steps so `applyInputsEdit` and `ModelRow` go first, then `ProviderForm`, with a vitest run between them (two red/green cycles inside one task). Alternatively make the new `ModelRow` props optional in the first commit and required in the second.

2. **NIT. Task 1 migration fixture is under-specified for key columns.** The type map ("text and varchar `'x'`") would give every `id`, FK, `provider` and `model_id` column the literal `'x'`, which breaks the primary keys, the FKs and `uq_llm_profiles_connection_model`. Fix: add "id, FK, `provider`, `model_id` and `name` columns are named explicitly per row (uuid4 strings for ids and FKs); the type map applies only to other NOT NULL columns".

3. **NIT. Task 6 Step 3 describes `_resolve_inputs` as overlapping cases.** Rule (c) is restated at the end of (d), and (d) mixes "new row" and "equal list". Fix: write four ordered cases. (1) Row exists and `input_modalities` not in `model_fields_set`: return stored list, stored `inputs` source, stored flag. (2) Row is None: `(modalities, None, False)`. (3) Row exists and modalities differ from `normalise_input_modalities(row.input_modalities)`: `(modalities, None, False)`. (4) Equal: stored list, stored source, stored flag.

4. **NIT. Spec R10 cites the wrong authority.** It says the refresh of sourced rows "follows the decision log's 'refreshes untouched values'". That sentence is in `conventions.md` and `product.md`, not in the decisions log, and the design's test-strategy line ("Sync fills only rows still flagged") is narrower. The behaviour is compatible with the design's "On save and on Sync, per model, first available wins" and with the existing limits and prices rule, so I do not count it as reopening a decision. Fix: cite the conventions steering file (Model catalogue paragraph). Task 9 Step 5 already records the rule under `## Build-time calls`; only the citation is wrong.

5. **NIT. Task 11 Step 3 (`/v1` untouched) is weak.** It diffs against `eca3c18` and asks the reader to "confirm no file named `public*` appears", but the worktree already carries the sandbox area's `services/` changes, so the output is noisy, and nothing runs the public-API tests. Fix: diff against the area's start commit: `git diff <area-start> HEAD --name-only | grep -Ei 'public|api_key'` must print nothing, and run `./venv/bin/python -m pytest unit_tests -q -m "not docker" -k "public or api_key"` as part of the gate.

## Requirement coverage (design Area (g) and log "Model capabilities")

| Requirement | Spec | Plan task |
|---|---|---|
| `input_modalities` JSONB NOT NULL, server default, Python default | R1 | 1 |
| Data step flags hosted rows only, recorded as an unlisted choice | R2 | 1 |
| `inputs` source group, `inputs_unconfirmed` beside `default_window`, not in the `sources` output | R3 | 2 |
| Fill order provider list, OpenRouter, LangChain, then unconfirmed; `False` is an answer | R4 to R7 | 3, 4, 5 |
| Edit clears source and flag; server decides user edits; provenance server-owned | R8 | 6 |
| Custom checkbox, unchecked by default, no provenance | R9, R13 | 2, 10 |
| Sync fills flagged rows, keeps user edits | R10 | 7 |
| Save and Sync messages count unconfirmed | R11 | 6, 10 |
| `capabilities_for` takes the stored value; agent response field | R12, R15 | 8, 10 |
| Source as small light text, no colour or badge | R13 | 10 |
| Parity test, scratch DB migration, one head | R2, R16 | 1, 11 |
| Builder-verifies: heads and merge state, per-provider list fields, three-way merge, `image_tool_message` measurement | R16 | 1 Step 1, 9, 11 Step 4 |

Every requirement has an acceptance criterion. Every task has failing tests with named assertions, files, signatures, run commands and a commit step. Items of §9 outside this area (content-block translation, token costs) are assigned to area i, consistent with `build-order.md`.

## Constraint checks

- No decision reopened. Audio, video, DOCX/PPTX preview, JSON upload and typed edit tools appear only as out of scope. Nothing from the Deferred or Not chosen lists is built.
- `/v1` and API keys untouched: no task edits `routers/public.py`, `public_*` services or key code. `capabilities` is not referenced in `routers/public.py` or any `public_*` module, so adding a field to `AgentCapabilitiesResponse` does not alter a `/v1` response. `agent_composition.capabilities_for` is shared with `/v1` runs; the added argument changes no `/v1` output.
- Alembic: one new revision `c4a9e1f7b3d6` (no id collision in `alembic/versions`), `down_revision` taken from `alembic heads` at build time, a chain test that follows later areas, and the parity gate in Task 1 Step 5. Downgrade is specified and tested. Neon is never migrated.
- Hosted-write trust boundary: provenance is server-owned, with tests for forged `sources.inputs` and `inputs_unconfirmed` on user-owned, flagged and new rows, and for Custom rows.
- Steering files: updated in Task 11 including `structure.md`.

## Verified assumptions (read in code)

- Head is `b5d1f7a2c9e4`; `llm_profiles.metadata_sources` is JSONB nullable and `default_window` lives in that blob.
- `_GROUPS = ("limits","prices")` filters `_model_response`; `SourceGroup = Literal["limits","prices"]` types `sources` on `ModelInput` and `ProviderModelResponse`; adding `inputs` as the plan says is required and sufficient.
- `_sources_blob(sources, default_window)`, `_apply_discovered`, the `_run_hosted` update loop, `_refresh_row` and the Custom write loop are where the plan says. The Custom loop never touches `metadata_sources`. The `keep_models` path leaves inputs alone.
- `CatalogEntry` has seven positional fields (Task 3's positional construction is valid). `_parse` already reads `architecture`. `langchain_card` calls `lookup_profile` imported into `model_catalog`. `ListedModel` has five fields and the OpenAI branch builds it positionally. The test helpers `_entry` and `_listed` pass extra keywords through.
- `capabilities_for` has two callers (`routers/agents._capabilities_response`, `agent_composition`). `as_dict()` is used once in the app and in tests that read single keys, so a new key breaks nothing.
- `build_model` and `make_model` accept `**fields`. `make_profile(db_session, workspace_id, *, name, status)` matches Task 8. The `/options` route exists in `routers/agents.py`.
- Frontend: the Save toast (`ProviderForm.tsx` l.273-277) and Sync toast (l.197) match the plan's edit points; `draftsFrom` and `emptyModel` are where the plan says.
- `test_schema_parity.py` compares nullability and presence of a server default only, so the plan's model and revision defaults agree.

## Unverified or wrong assumptions

- Spec R5 says Anthropic's list carries `capabilities.image_input.supported`. I could not fetch the API reference in this step. It matches my knowledge of the Models API, and Task 9 Step 1 re-checks it. If it is wrong the parser returns `None` and the merge falls through, so the failure is safe.
- That OpenAI and Gemini list items carry no modality field comes from documentation, not a live call. Task 9 covers it.
- Whether a real key is in the shell at build time is unknown. Task 9 has an explicit fallback that records "not run with a real key", which fits the brief's no-questions rule.

## Prior findings (previous review of the same documents)

1. MEDIUM, hosted update stored client-sent provenance: **Closed.** R8 and Task 6 make provenance server-owned, with `test_client_sent_inputs_source_and_flag_are_ignored`.
2. NIT, Task 10 left `npm run build` red: **Closed** by merging the frontend tasks (new finding 1 asks only for step order inside the merged task).
3. NIT, raw-SQL insert under-specified: **Closed** (INSERT ... SELECT over `information_schema` columns).
4. NIT, `structure.md` not updated: **Closed** (Task 11 Step 1).
5. NIT, an "image" word on the Models-page chip: **Closed** (R13 states no chip change).
