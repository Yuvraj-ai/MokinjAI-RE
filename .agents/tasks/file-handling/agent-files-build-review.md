# Agent Files switches (area h): column, validation, upload seam, run-start sentence, dialog

Area h adds `agents.files` (JSONB, NULL means all three switches off), validates it on write with `normalise_files`, gives `check_upload_allowed` its body, adds the "cannot process images" sentence to the Playground system prompt, and puts three switches in the agent config dialog. It matches the spec and plan, including the build-time calls recorded in the decision log. The Alembic chain stays linear, `/v1` and API key code are untouched, and nothing was deleted. The diff contains no secrets.

Watch for: replacing `files` on every PUT means a stale client that omits the field clears an agent's switches (**confirmed**, recorded in spec §8 as a known limit). The dialog hint hard-codes "30 days" (**confirmed**, recorded).

**Verdict**: APPROVED

## High-level view

The migration `a3f7c1d9e582` has the former single head `d9e2b6a4c8f1` as its parent and is its only child. It adds a nullable JSONB column with no server default, and the model attribute lands in the same commit. The recorded `alembic heads`, scratch-database up/down/up and `test_schema_parity` results agree.

Validation lives in `normalise_files` and runs only from `validate_agent` on write. `saved_input` does not carry `files`, so run-time revalidation, subagents and `/v1` cannot gain a new error path from a malformed stored value. Reads go through the resolver's lenient view, so a bad stored value returns null or its valid part instead of a 500, and the dialog agrees with what a run does.

The upload seam checks the switch before the model's capability, as specified, and raises the three specified codes. `/v1` sessions are refused earlier by area e's 404. The sentence is built per run from the current profile and only when `file_features` produced switches, so `/v1` never gets it. It adds no card, event or stored note (owner Q6).

<details>
<summary>Issues (2)</summary>

1. **Replace semantics clear switches for stale clients** — known and recorded; no action unless a second client appears.
2. **Hard-coded "30 days" in the Document output hint** — drifts if `FILES_EXPIRY_DAYS` changes; recorded in the decision log, optionally expose the setting later.

</details>

<details>
<summary>Details</summary>

## Hard constraints and recorded results

`git diff --name-only` over the area lists no `public`, `api_key` or requirements file. The `/v1` regression tests run against the persisted column and were shown to fail under two mutations (resolver called without `file_features`, resolver name added to `public.py`). Commit messages record failing-first runs for each task. The recorded gates (2218 backend passed, 21 skipped; frontend 200 passed, build ok, lint 40 problems equal to main's baseline) come from the commit messages and the verifies file. I did not re-run them.

## Validation and API

`normalise_files` follows R3: only `None` means NULL, `{}` normalises to NULL, unknown keys, non-bool flags, non-list media and entries other than `image` each give a field-named error, duplicates collapse in order, and a model without image input does not block the save. `_files_response` reads through `resolve_file_switches`, so the response reflects what the run honours.

## Frontend

`AgentFileSwitches` takes no model props and shows no note, matching Q6. `filesPayload` sends null when all are off. Field errors for `files` and `files.*` show under the switches. It uses the existing `Switch` primitive and light hint text.

</details>

<details>
<summary>File map</summary>

Backend: alembic `a3f7c1d9e582`, `models/agent.py`, `schemas/agent.py`, `routers/agents.py`, `services/agent_validation.py`, `agent_composition.py`, `agent_runtime.py`, `chat_files.py`, `file_switches.py` (docstring). Frontend: `api/agents.ts`, `lib/agentFiles.ts`, `AgentFileSwitches.tsx`, `AgentConfigDialog.tsx` plus tests. Steering: conventions, product, project-status, structure. Full diff: `git diff 7de98d4..HEAD` in `.worktrees/file-handling`.

</details>
