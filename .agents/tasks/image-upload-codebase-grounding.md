# Image and file upload to agents: codebase grounding (read-only)

Repo: `/home/imyuvi/projects/mokinjay project/mokinjay project` (main at 286883e). Paths below are relative to `backend/app/` unless they start with `frontend/`, `docker/` or `.worktrees/`.

## Summary

1. **Model capability metadata.** A model row (`llm_profiles`) stores only context window, compaction threshold, max output tokens and prices. No modality, vision or tool-calling column exists. LangChain's installed profile data does expose `image_inputs`, `pdf_inputs`, `audio_inputs`, `video_inputs` and `image_url_inputs`. It works for OpenAI, Anthropic and Gemini, and returns nothing for `custom` and for unknown ids. The context window is read from the same profile at save time (`model_profiles.lookup_max_input_tokens`, called from `routers/llm_profiles._resolve_window`). Image support can be read the same way, with no network call.
2. **Custom endpoint.** The Custom path has no per-model capability input today. A model is a row in `ProviderForm` / `ModelRow` (frontend) and `ModelInput` (backend). One new boolean column on `llm_profiles`, a new Alembic revision, and `ModelInput` / `ProviderModelResponse` / `ModelDraft` fields would cover it. The open `model-catalog` worktree touches every one of those files. The new work must be sequenced after it or rebased on it.
3. **Agent config.** An `Agent` is references plus scalars, with `params` and `web_search` as JSONB columns. A per-agent upload toggle fits either as a new column on `agents` or as a key inside a JSONB column. Validation lives in `services/agent_validation.py` and `services/agent_composition.validate_agent`.
4. **Chat input.** The input path is text-only end to end: `PlaygroundChatRequest.content` (string), `PublicChatRequest.message` (string), `ChatMessage.content` (Text), and `HumanMessage(content=str)` in `stream_turn`. There is no attachment column, no multipart route and no per-message file store. Existing upload plumbing (`routers/files.py`, `services/uploads.py`, `services/storage`) is reusable, but its MIME allowlist excludes images.
5. **Sandbox.** Sandbox hardening is partial. The container runs `--network none`, read-only root, non-root user, memory/CPU/tmpfs caps and a hard lifetime. It lacks `--cap-drop`, `--security-opt no-new-privileges`, `--pids-limit` and `--ulimit` flags. The agent's only file capability is one `execute_python` tool, offered only when files are attached and the backend is Docker-like. No find, read, edit or write-guard tools exist. Files the agent writes to `/app/output` are listed by name in the tool result, and the bytes are discarded.

---

## 1. Models and provider connections

### How a model is stored
- `models/llm_provider.py:10` `LlmProviderConnection` (table `llm_providers`): `provider` ("openai" | "anthropic" | "gemini" | "custom"), `base_url`, Fernet `encrypted_api_key`, `status` (verified | unconfirmed), `last_error`.
- `models/llm_profile.py:11` `LlmProfile` (table `llm_profiles`), one row per model: `model_id`, `name`, `provider` (denormalised), `provider_connection_id` (FK RESTRICT), `context_window` (int, required), `compaction_at_tokens`, `max_output_tokens` (nullable override), three prices, `status` (verified | failed), `last_error`. The legacy `base_url` and `encrypted_api_key` columns are unused.
- Schemas: `schemas/llm_provider.py` (`ModelInput`, `ProviderModelResponse`, `ProviderTestRequest`). `ProviderName` is defined in `schemas/llm_profile.py:7`.
- Router: `routers/llm_providers.py`. `_run_test` (~l.118-295) validates, resolves windows, probes the connection and each model, then writes everything in one commit. `_model_response` (l.38) builds the response.
- Backfill: `services/llm_backfill.py` only groups legacy profiles into connections. It carries no capability data.
- Probing: `services/llm_probe.py` (`check_connection`, `probe_models`) sends a minimal request per model. It records pass or fail and learns nothing about modalities.

### Capability metadata that exists today
- Stored per model: context window, compaction threshold, max output tokens, prices. Nothing about vision, tool calling or modalities.
- Computed on read, not stored: `services/agent_capabilities.capabilities_for` (l.~98) builds `Capabilities` from `lookup_profile`: max output, temperature, reasoning levels, seed/top_p/stop, `native_web_search`, `structured_output`, `tool_calling`, `context_window`, `output_formats`. Sent to the frontend as `AgentCapabilitiesResponse` (`schemas/agent.py:~55`).
- Defaults when the profile is empty: `structured_output` and `tool_calling` read `data.get(..., True)`. A Custom model is therefore always reported as tool-calling and structured-output capable. Any image flag read the same way needs an explicit default, because "unknown" currently becomes "yes".

### What LangChain's profile exposes (verified in `backend/venv`)
Installed: langchain 1.4.5, langchain-core 1.7.7, langchain-openai 1.7.1, langchain-anthropic 1.7.6, langchain-google-genai 4.4.1.

`init_chat_model("<spec>:<id>", api_key="x").profile` (the call `services/model_profiles.lookup_profile` makes, `lru_cache` 256) returned:

| Model | image_inputs | pdf_inputs | audio_inputs | video_inputs | image_url_inputs | max_input_tokens |
|---|---|---|---|---|---|---|
| openai:gpt-4o | True | True | False | False | True | 128000 |
| openai:gpt-3.5-turbo | False | False | False | False | False | 16385 |
| openai:o3-mini | False | True | False | False | True | 200000 |
| anthropic:claude-sonnet-4-5 | True | True | False | False | True | 200000 |
| google_genai:gemini-2.5-flash | True | True | True | True | True | 1048576 |
| openai:unknown-x | profile is `None`, so `lookup_profile` returns `{}` | | | | | |

Other keys seen: `text_inputs`, `text_outputs`, `image_outputs`, `tool_calling`, `structured_output`, `attachment`, `image_tool_message`, `pdf_tool_message`, `reasoning_output`.

Observations:
- Keys are present for all three hosted providers for known ids. Some entries are internally inconsistent: `o3-mini` has `image_inputs: False` but `image_url_inputs: True`. The profile data is third-party (models.dev) and is a hint, not a guarantee.
- `custom` is not in `_PROVIDER_SPEC` (`model_profiles.py:5-9`), so `lookup_profile("custom", ...)` always returns `{}`. Custom therefore cannot be auto-detected, which matches the requested checkbox.
- Context window lookup is one line: `lookup_max_input_tokens` reads `profile["max_input_tokens"]`. It is called from `routers/llm_profiles.py:53 _resolve_window`, which `routers/llm_providers._run_test` imports. An `image_inputs` lookup would sit beside it. The result would be written at the first save of a row, as `row.context_window` is.
- LangChain also has a content-block layer (`langchain-core` standard content blocks: image, file) and `image_tool_message` / `pdf_tool_message` flags. These were not exercised here.

### The `.worktrees/model-catalog` worktree (read only)
Branch `model-catalog` (b1b37c0, 5 commits ahead of main: model catalogue from OpenRouter, hosted model discovery, sync, "automatic models for OpenAI, Anthropic and Gemini"). 19 files, +1957 / -41. It is not merged into main.
- New Alembic revision `a3c8e5f1b7d2_model_metadata_sources.py` (down_revision `d7b2e9a4c6f1`, which is current main head, confirmed with `alembic heads`). It adds `llm_profiles.metadata_sources` (JSONB, nullable). **Any new migration written on main now would also use `d7b2e9a4c6f1` as its parent and create two heads.**
- `models/llm_profile.py`: adds `metadata_sources`.
- `schemas/llm_provider.py`: adds `SourceName`, `SourceGroup`, `ModelInput.sources`, `ModelInput.default_window`, `ProviderModelResponse.sources/default_window`, `ProviderTestResponse.defaulted`, `ProviderSyncResponse`. It also relaxes `models` to `default_factory=list, max_length=500`.
- `routers/llm_providers.py` (+272): discovery, sync, catalogue merge.
- New services: `model_catalog.py` (OpenRouter list plus `langchain_card` fallback), `model_discovery.py`, `provider_models.py` (lists models a key can use).
- Frontend: `api/llmProviders.ts`, `ModelRow.tsx`, `ProviderForm.tsx`, `applyFieldEdit.ts`, `ModelsPage.tsx` plus tests.
- **Capability relevance.** `model_catalog.CatalogEntry` records `text_output` only. OpenRouter's `architecture.input_modalities` is available in the same payload (`_parse` reads `architecture` for output modalities already) but is not parsed. `langchain_card` copies only name/window/output/`text_outputs`. The catalogue is a natural second source for input modalities, and it would be the place to add the "image supported" lookup for hosted providers.
- **Clash surface for new work:** `models/llm_profile.py`, `schemas/llm_provider.py`, `routers/llm_providers.py`, `ModelRow.tsx`, `ProviderForm.tsx`, `api/llmProviders.ts`, `llmProviders` unit tests, and the Alembic head. Recommendation: land or rebase after `model-catalog` merges, or make the new migration's `down_revision` the model-catalog revision and say so in the plan.

---

## 2. Custom endpoint path

### Backend
- `ProviderTestRequest.provider == "custom"` requires `base_url` (`routers/llm_providers.py` `_run_test`, "Custom providers require a base URL"). Models are submitted as `ModelInput` rows in the same request.
- Context window for a custom model is user-supplied: `_resolve_window` raises "Context window is required. This model id is not in the LangChain profile." when `supplied is None`.
- The write loop that copies `ModelInput` onto `LlmProfile` is at `_run_test` ("for m, (window, compaction), probe in zip(...)", `row.name = ...` through `row.status`). A new field would be copied there and in `_model_response` (l.38).
- Runtime: `services/agent_runtime.build_chat_model` (l.179) uses `init_chat_model("openai:<id>", base_url=..., api_key=...)` for custom. It passes no modality hints.

### Frontend
- `frontend/src/components/models/ProviderForm.tsx`: `emptyModel()` (l.~22), `draftsFrom()` (l.~39), payload mapping inside `execute` (l.~90-104). Custom is selected via `kind === 'custom'` (l.16, 100, 200, 308). Base URL input is rendered only for custom (l.~308).
- `ModelRow.tsx`: `ModelDraft` interface (all fields are strings), `ModelField` type excludes only key/id/savedStatus/savedError. A boolean would not fit the `onChange(field, value: string)` and `<Input type="number">` pattern, so it needs a separate checkbox handler.
- `frontend/src/api/llmProviders.ts`: `ProviderModel`, `ModelInput` interfaces.
- On main, `ModelRow` has the Model ID, Display name, expanded section (context, output, compaction, 3 prices). An "Image input" checkbox for custom rows fits the expanded section, or the main row when `kind === 'custom'`. `ModelRow` does not currently receive `kind`, so a prop would be added.

### Migration and parity tests
- `unit_tests/test_schema_parity.py` builds a scratch DB `<test_db>_parity` by running `alembic upgrade head` in a subprocess, then compares nullability and server-default presence column by column against `Base.metadata`. A new column on `llm_profiles` needs: (a) the model attribute, (b) an Alembic revision that adds it with matching nullability and `server_default` presence, (c) a linear chain (one head).
- For a non-null boolean on existing rows, the migration needs `server_default=sa.false()` and the model needs `server_default=text("false")` (or the column is nullable in both). A server default on only one side fails the parity test.
- `test_repo_hygiene.py` is a separate guard (no gitlinks).
- Existing tests that construct `ModelInput` / `ProviderModelResponse`: `unit_tests/test_llm_providers.py`, `test_llm_profiles.py`, `test_models.py`; frontend `ModelRow.test.tsx`, `ProviderForm.test.tsx`.
- Main head today: `d7b2e9a4c6f1`. Worktree head: `a3c8e5f1b7d2`.
- Per `.kiro` rules: verify migrations on a scratch local DB. Do not run against Neon without approval.

---

## 3. Agent configuration

- `models/agent.py:19` `Agent`: scalars (`name`, `description`, `system_prompt`, `llm_profile_id` nullable FK SET NULL, `source_prompt_id`, `structured_output_id`), JSONB `params` (dict, non-null) and `web_search` (nullable). Join tables: `AgentSkill`, `AgentTool`, `AgentDocument`, `AgentConnector`, `AgentSubagent`, `AgentDataSource`. Nothing is frozen; the agent is re-validated each run.
- Request model: `schemas/agent.py:15` `AgentWriteRequest` (name, description, `llm_profile_id`, system_prompt, `params`, `structured_output_id`, `web_search`, id lists, `folders`, `documents`, `data_sources`).
- Composition: `services/agent_composition.validate_agent` (l.138) loads the profile (must be `verified`), computes `Capabilities`, calls `normalise_params` and `normalise_web_search`, loads structured output, skills, tools, attachments, connectors, data sources, subagents, then raises `CompositionError` or returns `ValidatedAgent` (l.109). `saved_input` (l.536) rebuilds `AgentInput` from the stored row, which is how the runtime re-resolves each turn. A new setting must be added to `AgentInput`, `saved_input`, `validate_agent`, `ValidatedAgent`, the router's create/update/duplicate/response mapping (`routers/agents.py`, which also has a known duplicate gap for data sources) and `AgentResponse`.
- Capability gating pattern to copy: `normalise_web_search` refuses `method == "native"` when `capabilities.native_web_search` is false, with a `FieldError`. A rule "upload enabled requires model image support (for images)" fits `agent_validation.py` in the same shape. The same check should be repeated at run start, since the model may be swapped after the agent is saved (Playground applies the same pattern for OpenUI: router check plus runtime recheck in `stream_turn`).
- Storage choice for the toggle: a JSONB key in `params` is rejected by `normalise_params` ("is not supported by the selected model") unless added to `supported_parameters`. `web_search` is the closest existing example of a nullable JSONB feature setting. A real column avoids the parity-test subtlety but needs a migration. This is an owner decision (see open questions).
- Frontend: `frontend/src/components/agents/AgentConfigDialog.tsx` (736 lines). `FormState` init at ~l.50-80, `capabilities` derived l.217, payload build l.279, web search section around l.432+. `AgentCapabilities` type is consumed by `ThreadPane` (`capabilities` prop l.23) to gate `OutputFormatSelector`; the same prop is where an `image_input` capability and the agent's upload flag would arrive.
- The Playground path to capabilities: `routers/agents.py:182 _capabilities_response(profile)`.

---

## 4. Chat input path

### Today
1. **Frontend:** `ThreadPane.tsx` `send()` (l.169) posts through `frontend/src/api/playground.ts` `openStream` (l.117-131): `fetch(..., body: JSON.stringify({ content, output_format }))`. SSE is parsed by `streamSessionChat` (l.181). Axios is not used because it cannot read a stream.
2. **Playground:** `routers/playground.py:99 chat_in_session` takes `PlaygroundChatRequest` (`schemas/playground.py:60`: `content` 1-32,000 chars, `output_format`). It creates an `Execution` with `input_data={"content", "output_format"}` and calls `stream_turn(workspace_id, session_id, content, execution_id, output_format, ...)`.
3. **Public:** `routers/public.py:161 public_chat` takes `PublicChatRequest` (l.51: `agent_id`, `message` 1-32,000, `conversation_id`, `stream`) and calls the same `stream_turn`. Buffered mode folds the stream into one JSON reply. It already holds the HTTP connection up to 2 minutes while queued.
4. **Runtime:** `services/agent_runtime.stream_turn` (l.780):
   - Inserts a user `ChatMessage` (content string) and an assistant row before validation.
   - Validates the agent, stages attached library files (`_stage_files`, l.463) into a temp dir, plans a sandbox slot, builds tools and the graph.
   - Builds history as `HumanMessage(content=row.content)` / `AIMessage(content=row.content)` (plain strings) and appends `HumanMessage(content=content)`.
   - Runs `graph.astream_events`, streams `token`, `reasoning`, `activity`, `queued`, `content_reset`, `done`, `error`.
   - Cleans up the sandbox, slot and staging dir in `finally`.
5. **Persistence:** `models/chat.py:ChatMessage` columns are `content` (Text), reasoning, activity, structured, status, usage, cost_usd, execution_id, output_format. No attachment reference. `schemas/playground.py:ChatMessageResponse` mirrors this.

### What would have to change to carry attachments (facts, no design)
- **Transport.** Both request bodies are JSON with bounded strings. The existing multipart precedent is `routers/files.py:300 upload_document` (`UploadFile`, chunked read at `UPLOAD_CHUNK_BYTES`, size gate at `STORAGE_MAX_UPLOAD_BYTES` = 95 MiB). Base64-in-JSON inflates by ~33% and would need a larger JSON body limit. The SSE client in `playground.ts` is fetch-based, so it can send `FormData`. A two-step flow (upload, then reference ids in the chat request) reuses the files precedent and keeps the chat request small.
- **Message schema.** `ChatMessage` has nowhere to hold per-message attachments. History is rebuilt from text only, so images attached in turn 1 would be absent on turn 2 unless the history builder re-reads them from storage. Replay (`ChatMessageResponse`) and the frontend `ChatMessage` type would need the same field.
- **Model input.** `HumanMessage(content=str)` must become a list of content blocks (text plus image/file blocks) for vision-capable models. LangChain's standard content blocks (core 1.7.7) are the supported way, per the project rule to use LangChain where an official implementation exists.
- **Storage.** `services/storage` (`FilesystemStorage`, `S3Storage`, `build_storage_key(workspace_id, document_id)` which takes no client text, so it is path-traversal-safe by construction) can hold the bytes. Existing keys are `workspaces/<ws>/files/<document_id>`. `documents` rows are library files tied to `file_folders` and are used for agent attachment. Whether chat uploads should become `documents` rows (and show in the Files library) or a separate table is undecided.
- **Upload validation.** `services/uploads.py:ALLOWED_UPLOAD_MIME_TYPES` is text, markdown, csv, json, pdf, docx, xlsx. **Images are not allowed.** The MIME type comes from the client's declared `Content-Type` header (`routers/files.py` l.312-313). There is no magic-byte or content sniff, so a renamed file passes. For images, the declared type is also what would be handed to the provider.
- **Execution records.** `Execution.input_data` stores `{"content", ...}`. Attachments would need to be recorded or deliberately excluded from activity logs.
- **Public API.** `/v1/chat` is a documented external surface. The `.kiro` rules say do not decide public API exposure without asking the owner.
- **Sandbox hand-off.** For non-image files the existing path is the staging dir: `_stage_files` downloads bytes to a temp dir, the Docker backend mounts it read-only at `/app/data` (`-v host_data_dir:/app/data:ro`), and the Instabox backend tars it up at `start()` (`instabox_backend.py:96-109`; it silently sends an empty tar when the payload exceeds `DIRECT_UPLOAD_LIMIT`). Per-call small inputs also exist: `SandboxSession.execute_python(code, files={name: bytes})` writes into `/app/work/inputs` (base64 over the socket, `MAX_FRAME_BYTES` 16 MiB).
- **Cost and context.** `agent_runtime._add_usage` records usage from `usage_metadata`. Image tokens would land in the same counters. Compaction (`compaction_at_tokens`) is stored per model but this investigation did not find where history is compacted at run time. Not verified.

---

## 5. Sandbox today

### Components
- `services/sandbox/kernel.py` (stdlib-only, baked into the image): Unix-socket server with one persistent `namespace` per run; `SIGALRM` per-job deadline; `SandboxContext` (`ctx`) with `list_inputs`, `input_path`, `read_input`, `write_output`, `work_file`, `log`, with a `_inside` helper that rejects absolute paths and `..` escapes via `realpath`. `ctx` is bound only for user-defined tools (`_run_tool`, l.229). `execute_python` code runs in the shared namespace **without `ctx`**.
- `services/sandbox/session.py` `SandboxSession`: lazy start, lock, `execute_python`, `execute_tool`, `_collect_outputs`; `uses_docker` is true for backend `auto`, `docker` or `instabox`.
- `services/sandbox/backends.py`: `ContainerSpec`, `SandboxConfig` (defaults: 256m, 0.5 CPU, user `1000:1000`, network `none`, read-only true, tmpfs 64 MB each, 30 s timeout, 1800 s max run), `TIERS` by largest attached file (256m, 512m, 1g, 2g), `SubprocessBackend` fallback (no isolation boundary), `select_backend`.
- `docker_backend.py`: `_run_command` (l.~190) flags: `-d --rm --name --label mokinjay.sandbox=1 --memory --memory-swap(=memory) --cpus --network none --user 1000:1000 --tmpfs /app/work (mode=1777) --tmpfs /app/output (mode=1777) -v ipc:rw -v data:ro --workdir /app/work --read-only`. The container runs `sleep <max_run>` and the kernel is started with `docker exec`. `sweep()` removes stale labelled containers. `collect_outputs()` reads `/app/output` via `docker exec tar` and extracts with `filter="data"`.
- `instabox_backend.py` plus `sandbox/daemon/`: the remote execution path (token plus HMAC). Not read in depth.
- `budget.py`: per-workspace memory budget and FIFO wait queue (`SlotRequest`, `SandboxBusy`, max 2 min, max 20 waiting). In-process only.
- `docker/Dockerfile.sandbox`: `python:3.12-slim`, unpinned `pandas openpyxl python-docx pypdf`, kernel copied to `/app/kernel.py`, `ENTRYPOINT []`.

### Hardening present vs absent (from `_run_command` and a repo grep)
- Present: no network, read-only root fs, non-root user, memory with swap pinned, CPU cap, size-limited tmpfs, read-only data mount, lifetime bound (`sleep`, `--rm`, sweep), output extracted with the tar `data` filter, `ctx` path containment, OOM and timeout classification.
- Absent (grep for `cap-drop`, `no-new-privileges`, `pids-limit`, `cap_drop`, `pids` under `services/sandbox`, `docker/` and `backend/deploy` found nothing): `--cap-drop ALL`, `--security-opt no-new-privileges`, `--pids-limit` (fork bomb is bounded only by memory), `--ulimit` (nofile, fsize), custom seccomp or AppArmor profile, `--ipc none`, `noexec`/`nosuid`/`nodev` on the tmpfs mounts (the tmpfs flags set `size` and `mode` only), a `--hostname`/DNS override, and a log-driver cap.
- The ipc dir is mounted `rw` into the container, shared with the host.
- The subprocess backend (`SANDBOX_BACKEND=subprocess`) has no network namespace or read-only root. `sandbox_python_tool` is not offered for it by design (`session.uses_docker`).

### What the agent gets for files now
- Tool registry: `tools/builtin.py` has only `current_time` and `word_count`. `tools/registry.py` provides `@tool(key, name)`, which validates the source with `extract_schema` (docstring with `Args:`, type hints, return annotation) at import time. Built-ins run in-process (not in the sandbox). `agent_runtime.build_tools` wraps them with `StructuredTool.from_function`. Built-ins are selected per agent through `AgentTool` or skills (`effective_tool_names`), so **nothing is attached to every agent automatically**. A mandatory tool set does not exist yet.
- Files: `agent_runtime.build_tools` (l.~335) adds `sandbox_python_tool(session, filenames)` **only if** `validated.attached_documents and session.uses_docker`. Its description (`agent_tools.py:121`) names the mounted files, says `/app/data` is read-only, `/app/work` scratch, `/app/output` captured, lists pandas, openpyxl, python-docx, pypdf, no network, 30 s default timeout, print summaries only.
- Tool result shape: `{"stdout","stderr","ok","error","files":[names]}`. stdout and stderr are truncated at `STDOUT_LIMIT` = 20,000 chars. Tool timeout is 60 s (`TOOL_TIMEOUT_S`). Activity-card values are capped at 8,000 chars and 200 events.
- File names exposed to the model are sanitised by `_attachment_name` (l.443): strips separators and leading dots, caps at 120 chars, dedupes with ` (n)`.
- Resilience: `services/agent_resilience.py` retries transient tool errors twice, returns other errors to the model, and stops calling a tool after 3 failures per run.
- User-defined tools: `agent_tools.user_tool` runs the tool body via `session.execute_tool` with `ctx`. This is how `ctx.read_input`/`write_output` are reachable, but only through a tool the workspace author wrote.
- Files get to the container only as a read-only mount, snapshotted at run start from storage. Nothing is writable into `/app/data`.

### Concrete gaps and risks (facts)
1. **No file discovery tool.** The model only learns file names from the tool description string (`mounted = ", ".join(filenames)`). There is no `list_files`, glob or grep. It has no metadata (size, type, page count).
2. **No read tool.** Reading is entirely LLM-written Python. Nothing steers it to pypdf vs pandas vs python-docx, handles encodings, paginates large text, or caps output other than 20k char truncation.
3. **No edit or write tool, and no read-before-write guard.** The agent cannot modify the library files (mount is `:ro`). Edits mean writing a new file to `/app/output`. Nothing tracks whether the agent read what it is overwriting. `/app/work` persists within the run but `execute_python` code has no `ctx` helper.
4. **Output files are discarded.** `sandbox_python_tool` returns only `[row.name for row in result.generated_files]`. `GeneratedFile.data` is not stored, not surfaced to the user and not downloadable. Output is wiped between jobs (`_reset_directories` empties `/app/output` per job), so a file written in call 1 is gone after call 2.
5. **Python tool only exists when files are attached.** An agent with no attached files has no sandbox Python and no file tools. Chat-uploaded files would need this condition widened, or per-turn staging.
6. **Library availability.** Image is minimal: no Pillow, no OCR, no PDF renderer, no image libs, no `python-pptx`, no `xlrd`/`chardet`. Versions are unpinned, so image rebuilds are not reproducible except by tag. The tool description promises specific libraries, and the Dockerfile is its only enforcement (`test_sandbox_image.py` is `docker`-marked and opt-in).
7. **Size and memory.** Upload ceiling 95 MiB; tiers up to 2 GB memory. Output tmpfs 64-512 MB is copied fully into backend memory by `_collect_files`. The 16 MiB socket frame cap bounds per-call inputs. Instabox sends an empty data tar if the staged payload exceeds `DIRECT_UPLOAD_LIMIT` (not investigated further).
8. **Upload gate trusts the declared MIME type.** No magic-byte check. DOCX/XLSX are zip files (zip bombs, decompression ratio). PDFs and zips are parsed by in-container libraries only.
9. **Escaping and names.** Attachment names are sanitised and `ctx._inside` uses `realpath`. `SandboxContext.input_path` is sound, but the free-form Python path (`execute_python`) has no path guard beyond the read-only mount and container isolation. `tarfile ... filter="data"` protects extraction on the host.
10. **Shared namespace across calls.** `execute_python` jobs share one namespace for the whole run, so a variable can leak between calls. This is deliberate and helps pandas workflows, but it is not isolated between subagents only because each subagent opens its own session.
11. **Missing container flags** (see hardening list above): no cap-drop, no-new-privileges, pids and ulimit limits. A plain `--read-only` root with a `1777` tmpfs allows exec from `/app/work`.
12. **Telemetry.** Tool calls are logged to activity with args (capped). File contents sent to a vision model would not be shown there; the policy is not defined.
13. **Prompt guidance.** `_system_prompt` has no file-handling instructions (no "read before write", no format hints). The only guidance is the tool description.
14. **Resource accounting.** `_sandbox_config` sizes the tier only from `attached_documents`. Chat uploads would not enter the tier or the workspace memory budget unless that function is extended.

---

## Open questions for the owner

1. **Image flag storage and default.** Boolean column on `llm_profiles` (`supports_image_input`), or a modalities JSONB? What should the value be for hosted models LangChain does not know (`lookup_profile` returns `{}`): off, or ask the user as for Custom?
2. **Hosted-provider lookup source.** Use LangChain's profile `image_inputs`, the OpenRouter catalogue from `model-catalog`, or both with precedence? Should the stored value be re-synced when the catalogue updates, or fixed at first save (as the brief says)?
3. **Sequencing with `model-catalog`.** Merge that branch first, then add the image field on top, or build against main and rebase? Both add an Alembic revision off `d7b2e9a4c6f1`.
4. **"Image and file upload" scope.** Is a "file" a chat-turn attachment (per message), a library document, or both? Are images the only new type, or also audio/video? Should PDFs go to the model as native file blocks when the model supports `pdf_inputs`, or always through the sandbox?
5. **Per-agent switch.** One toggle for both images and files, or separate ones? Column on `agents` or inside a JSONB? What happens to a saved agent when its model is changed to one without image support: block the save, silently turn the toggle off, or reject at run time?
6. **Public API.** Should `/v1/chat` accept attachments in this feature? If yes, which transport (multipart, base64 JSON, or upload-then-reference ids), and what limits?
7. **Persistence and retention.** Are chat uploads stored in `documents`/the Files library, a new table, or ephemeral? How long are they kept, and are they replayed to the model in later turns?
8. **Allowed types and limits.** Which image MIME types, max count and bytes per message, and should the server sniff content instead of trusting the declared `Content-Type`?
9. **Mandatory file tools.** Should the new find/read/edit tools attach to every agent that has files (non-optional), or to every agent? Should they run in the sandbox (and so need the container) or as host-side built-ins? Should they work when only the subprocess backend is available?
10. **Output files.** Should files the agent writes be saved, shown and downloadable to the user? If so, where do they live and who can fetch them?
11. **Hardening bar.** Is it acceptable to add `--cap-drop ALL`, `no-new-privileges`, `--pids-limit` and `--ulimit` defaults (and `noexec` tmpfs, which could break users' own tools that write scripts), and to rebuild the image with pinned versions? Is the Instabox daemon path in scope for the same hardening?
12. **Workflows deprecation** is the first item in the user's message. It is only mentioned here as a route and sidebar fact: `frontend/src/App.tsx:34-35`, `components/layout/Sidebar.tsx:11`. It is not part of this report's scope.

## Notes on method
- No tracked file was edited. Only this report was written.
- `lookup_profile` results were obtained by running `init_chat_model(...).profile` in `backend/venv` with a dummy key. No network request to a provider was made, and whether the profile data is bundled or fetched at runtime was not verified.
- Not read in depth: `sandbox/daemon/`, `instabox_backend.py` past staging, `agent_resilience.py` internals, compaction logic, `docs/` (local-only), frontend `ThreadPane` message rendering.
