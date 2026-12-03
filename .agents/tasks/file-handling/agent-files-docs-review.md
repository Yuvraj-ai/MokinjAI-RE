# Review: area (h) agent Files switches, spec and plan

Reviewed: `docs/superpowers/specs/2026-11-26-file-handling-agent-files-spec.md` and `docs/superpowers/plans/2026-11-26-file-handling-agent-files.md`, against the design (Area (h), §5.1, §5.2, §5.4, §9, §10.3), the decision log (including Deferred, Not chosen, Build-time calls) and the brief. Code state read in `.worktrees/file-handling`.

An earlier review file for this area existed (CHANGES_REQUESTED, 1 MEDIUM, 7 NIT). The prompt did not name it as a prior review, so this is a fresh pass. The current documents already contain the earlier fixes (dialog test reads capabilities from `options.llm_profiles`, `if raw is None` guard, resolver-based response mapping, explicit activity/content comparison for Q6).

Verdict: **APPROVED** (0 HIGH, 0 MEDIUM, 5 NIT).

## Coverage against the design

| Design item | Where covered |
|---|---|
| `agents.files` JSONB nullable, no server default, one linear Alembic chain, parity | R1, Task 1 (head verified, scratch DB up/down/up, `test_schema_parity`) |
| `AgentFiles` shape, only `image` accepted, unknown keys/types are `FieldError`, unsupported-model save is not an error | R2, R3, Tasks 2 to 4 |
| API create/update/read, RBAC unchanged | R4, Task 4 |
| Duplication copies it | R5: no agent duplicate exists (verified: no route, no UI action, none on `eca3c18`); met structurally, recorded as a build-time call |
| Resolver reads the real column, lenient on malformed | R6, Tasks 5 and 7 |
| Upload refusals `document_upload_off`, `media_upload_off`, `media_type_not_supported`; no stored object or row; `/v1` sessions 404 first | R8, Task 6 |
| Run-start sentence, rechecked each run (model swap), unconfirmed inputs text only | R9, Task 7 |
| No dialog note, no activity card (Q6) | R10, R9, Task 7 event-sequence test, Task 10 dialog test |
| Three switches in the dialog's Files box, payload, 422 display | R10, Tasks 9 and 10 |
| §5.2 `/v1` regression against the persisted column; public router and key code not edited | R11, Task 8, Task 11 `git diff` check |
| §9 items 1 and 11 (heads; no audio/video) | Task 1, Task 2 `test_audio_and_video_are_rejected`, Task 11 |
| Deferred and Not chosen lists | Nothing built: audio/video rejected, no JSON upload, no previews, no image branch (area i), no history replacement (area i) |
| Decisions not reopened | Q3, Q6, log wording on switches and model-lacks-type behaviour are followed as written |

## Findings

1. **NIT. Plan Task 6, Step 4 does not name the route-level image test that the seam change breaks.** `test_chat_upload.py::test_image_upload_answers_400_media_type_not_supported_until_area_i` (l.151) uploads a PNG to the `chat_session` fixture's agent. With the new seam that agent has Image off, so the answer becomes `media_upload_off` and the test fails. Step 4 names only the service-level image test and falls back on "if another test fails, fix its agent fixture". Fix: add to Step 4 "`test_image_upload_answers_400_media_type_not_supported_until_area_i` gets an agent with `files={'media_upload': ['image'], 'document_upload': False, 'document_output': False}` (and profile `None`), so it still reaches area e's refusal".

2. **NIT. Spec §6 and plan disagree on the composition test list.** The spec lists two tests in `test_agent_files_composition.py`; Task 3 writes five (`test_validate_returns_the_normalised_files`, `test_invalid_files_raise_a_composition_error`, `test_text_only_model_with_image_on_validates` in addition). Fix: add the three names to spec §6.

3. **NIT. "Stores NULL" is JSON null when the ORM sets `None` explicitly.** `Agent(files=None)` and `agent.files = None` on a `JSONB` column without `none_as_null=True` persist the JSON literal `null`, not SQL NULL (only an omitted attribute gives SQL NULL; `web_search` has the same behaviour). Every reader in this area (resolver, response mapping) treats both as off, so nothing breaks, but R2/R3 wording and a `psql ... files IS NULL` check would be wrong. Fix: reword R2 to "stored as null (SQL NULL or JSON null; both read as all off)", or write `sqlalchemy.null()` on all-off in `create_agent`/`update_agent` and add a `SELECT files IS NULL` assertion to `test_all_off_is_stored_as_null`.

4. **NIT. Task 11 Step 3 adds a steering line that contradicts existing steering.** `project-status.md` l.73 and `conventions.md` l.51 say "Agent duplication does not copy data-source attachments", which implies a duplicate feature exists. The spec verified there is none. Fix: have Step 3 correct those two lines to say no agent duplicate exists (and that `files` is part of the write shape if one is added), instead of appending a second statement.

5. **NIT. `media_notice` with a missing profile is not specified.** Interfaces say `not accepts_image(profile.input_modalities)`; `validated.profile` can be absent where code guards it (`if validated.profile else None`). Fix: write it as `accepts_image(getattr(profile, "input_modalities", None))` and add a `media_notice(FileSwitches(True, False, False), None)` case (returns the sentence) to `test_media_notice_is_none_without_switches`'s sibling.

## Verified Assumptions

- Alembic head in the worktree is `d9e2b6a4c8f1`; nothing chains on it; `a3f7c1d9e582` is unused. `env.py` refuses remote hosts without `ALLOW_REMOTE_MIGRATIONS=1`; `test-env.fish` points only at local `mokinjay_test`.
- `Agent.web_search` precedent (JSONB nullable, no default) matches the planned column; `AgentInput` is a frozen dataclass whose new defaulted field fits after `data_sources`; `ValidatedAgent.files` fits after `agent_id`.
- `check_upload_allowed(agent, profile, category)` exists as a no-op seam at `chat_files.py:138`, called after `sniff_family` and before the image refusal and size cap, as the spec states. `category_for` puts every chat-allowed document type in `document` and every image in `image`, so no allowed type escapes the switch.
- The upload route loads agent and profile from the session and answers 404 for `api_key_id` sessions before the seam.
- `resolve_file_switches` reads `agent.files` through `getattr`, returns off for non-dicts and requires `"image"` in a list, which matches the response mapping the plan builds from it.
- `stream_turn` computes `file_switches` only when `file_features` is true and builds `file_block` from it; the planned notice composes there without touching `/v1`.
- `routers/public.py` is the only `/v1` consumer of `saved_input`/`validate_agent`; `AgentResponse` and `_build_response` are not used outside `routers/agents.py`.
- Test helpers named in the plan exist (`setup_agent`, `Capture.graph_calls` with kwargs at index 3, `build_model(**fields)`, `fixed_model_profile`, `payload`, `make_profile`, `getToasts`, `Switch` with `label`/`aria-label`, `AgentCapabilities.input_modalities`). Only two existing test files call the upload path (`test_chat_files_service.py`, `test_chat_upload.py`).
- No agent duplicate exists in route, UI or on base `eca3c18`.
- Spec test names match plan tasks for validation, router, runtime, upload-switch and regression tests.

## Unverified / Wrong Assumptions

- Wrong (minor): steering says agent duplication exists (finding 4).
- Wrong (minor): "stores NULL" is JSON null for an explicit `None` (finding 3).
- Unverified until built: that the dialog's Save button enables in the mocked test environment (the plan already awaits it); that `test_agent_query_counts` stays unchanged (the mapping adds no query by construction).
