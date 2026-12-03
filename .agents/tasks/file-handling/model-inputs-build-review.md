# Model Inputs (Text, Image) on the Models page: build review

Area (g) adds `llm_profiles.input_modalities`, fills it for OpenAI, Anthropic and Gemini connections from the provider list, OpenRouter and LangChain (first answer wins, `False` is an answer), lets the creator edit it, and exposes it as `Capabilities.input_modalities`. The diff (69ad8ce..HEAD, 10 commits, 33 files) matches the spec requirement by requirement. The coder's recorded results are 1504 backend tests passed (baseline 1446), 184 frontend tests passed, build clean, and lint unchanged from main. I did not re-run the suites.

Watch for: nothing blocking. Hosted rows read "inputs not confirmed" until a Sync, which the spec accepts (confirmed).

**Verdict**: APPROVED

## High-level view

The migration is one linear revision (`c4a9e1f7b3d6`, parent `b5d1f7a2c9e4`, the only revision with that parent). The column is JSONB NOT NULL with a server default, and the ORM adds a Python default. The data step flags only hosted rows, keeps existing blob keys, and downgrade restores the blobs.

Provenance is server-owned. `_resolve_inputs` treats an absent field as "keep stored", an equal list as "keep stored source and flag", and a changed list or new row as user-owned. A client-sent `sources.inputs` or `inputs_unconfirmed` is ignored on every write path. Custom rows never receive blob keys from this area.

Discovery merges provider list, OpenRouter, then LangChain. Sync refreshes only rows that hold an `inputs` source or the flag, and only when discovery answered. Capabilities read the stored row, not the LangChain profile.

The frontend adds the Inputs group, the source and unconfirmed text, `applyInputsEdit`, payload modalities, and the save and sync toast counts. `routers/public.py` and the API-key files are untouched, no file is deleted, and no secret appears in the diff or the `.kiro` edits.

<details>
<summary>Issues (2)</summary>

1. **Untick-and-retick on a flagged row (possible, minor)** — on a hosted row, if the user toggles Image input and toggles back before saving, the client clears the flag but the server sees an equal list and keeps the stored flag, so the note reappears after save. This matches R8 as written. No change needed.
2. **Other `capabilities_for` callers default to text (confirmed, by design)** — only `agents._capabilities_response` and `agent_composition` pass the stored value, as R12 lists. Areas h and i must pass it when they consume the capability.

</details>

<details>
<summary>Details</summary>

### Server-owned provenance in the hosted update path

`_run_hosted` strips any client `sources.inputs` before calling `_resolve_inputs`, then re-adds only the stored source. A forged claim on a user-owned row, a cleared flag on a flagged row, and a new row with claims are each covered by a named test. Sync's `_refresh_row` keys on the stored blob, so a forged source cannot make a user-owned row refreshable.

### Migration

The upgrade matches R2. The downgrade uses `NULLIF((blob - 'inputs_unconfirmed') - 'inputs', '{}')`, so an emptied blob returns to NULL. Three migration tests run on a scratch database, and the coder recorded an upgrade, downgrade, upgrade cycle there. The hosted `.env` database was not used.

### Test coverage

Every test named in the spec's section 6 list exists. Not tested: a real-provider three-way merge (no key in the environment, recorded as "not run with a real key", as R16 allows).

</details>

<details>
<summary>File map</summary>

- `alembic/versions/c4a9e1f7b3d6_*`: new revision, column plus data step.
- `models/llm_profile.py`: column and blob comment.
- `routers/llm_providers.py`: `_resolve_inputs`, `_sources_blob`, `_apply_discovered`, `_refresh_row`, Custom write, response fields.
- `routers/agents.py`, `services/agent_composition.py`, `services/agent_capabilities.py`, `schemas/agent.py`: capability plumbing.
- `schemas/llm_provider.py`: request and response fields, validator.
- `services/model_inputs.py` (new), `model_catalog.py`, `provider_models.py`, `model_discovery.py`: parsing and merge.
- Frontend `ModelRow`, `ProviderForm`, `applyFieldEdit`, `api/*`: Inputs UI and payload.
- `.kiro/steering/*`: state notes. Tests: 13 backend files, 3 frontend files.

Full diff: `git diff 69ad8ce..HEAD` in `.worktrees/file-handling`.

</details>
