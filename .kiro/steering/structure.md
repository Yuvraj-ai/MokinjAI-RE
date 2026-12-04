---
inclusion: always
---

# Repository structure

```
backend/
  app/
    main.py            FastAPI app, router registration, /health, /health/db, /v1/models stub, public sub-app, WS
    config.py          Pydantic Settings (repo-root .env)
    crypto.py          Fernet helpers (LLM keys, connector secrets, DB URIs)
    database.py        async engine/session
    db_url.py          normalises libpq/Neon URLs for asyncpg (pooler hosts get no prepared-statement cache)
    logging.py         app logging (backend/logs/applog.log, daily rotation; the test suite writes there too)
    models/            agent, api_key, chat, cloud_connection, connector, execution, external_database,
                       chat_file, knowledge (file folders + documents), llm_profile, llm_provider, prompt, resource_usage,
                       search_credential, session, skill, storage_purge, structured_output, tool, user, workflow, workspace
    schemas/           Pydantic request/response models
    routers/           agents, api_keys, auth, cloud_connections, connectors, executions, external_databases,
                       chat_files (metadata, download, preview, save to library, delete), files, imports, llm_profiles, llm_providers, playground, prompts, public, search_credentials,
                       skills, structured_outputs, tools, users, workflows, workspaces, activity
    services/          domain logic (see below)
    tools/             built-in @tool registry (builtin.py, registry.py)
    middleware/        auth + RBAC dependencies
    engine/            LEGACY workflow DAG executor + modules (agent, prompt, transform, conditional, http_request, output)
    workers/           Celery app/tasks (legacy path)
    websocket/         execution WS manager (no publishers wired)
    utils/             security helpers, errors, tokens (tiktoken)
  services (selected):
    agent_runtime / agent_composition / agent_capabilities / agent_tools / agent_validation / agent_dependencies
    agent_resilience (tool retry/error/failure-limit middleware, ToolTimeoutError, queue limits)
    file_guides/ (instruction packs: xlsx, docx, pptx, pdf, common; loader renders {{office}} sections)
    llm_backfill (turns legacy LLM profiles into provider connections + models)
    structured_output (pure compiler, no DB)   skill (compiler)   tool_schema (AST extraction)
    connector_catalog / connector_runtime / custom_mcp / custom_mcp_oauth      web_search      model_profiles / llm_probe
    demo_workspace / demo_samples/             guest workspace provisioning, sample documents and expiry cleanup
    model_catalog (OpenRouter daily fetch, ID matching, merge of sources)   provider_models / model_discovery (provider model lists, chat-model filter)   model_inputs (Text/Image input modalities)
    api_keys (incl. agent access) / public_limits   sessions / otp_store / telegram / seed
    activity (dashboard + logs aggregations over executions)
    output_formats (Markdown/OpenUI eligibility, threshold, committed openui_prompt.txt)
    reasoning_levels (closed level set, validator, LangChain-derived levels)
    openui_repair (one model call that returns corrected OpenUI statements; attempts, staleness, execution record)
    sandbox/       kernel.py (stdlib-only), protocol, backends (Docker, Subprocess, Instabox), session,
                   office.py (host side: OfficeRequest, ExecOutcome, outcome classification, exec_as), fileops/office.py (in-box
                   prepare, finish, cleanup for the office tools), daemon office route,
                   budget (per-workspace memory budget + FIFO wait queue, SlotRequest, SandboxBusy), daemon/
    data_sources/  guard (sqlglot), mongo_guard, postgres, mysql, mongo, ssrf, schema_cache
    storage/       base, filesystem, s3, lifecycle (B2 backstop rules CLI)
    chat_files (chat uploads + generated files: store, link, expire)   file_sniff (content type sniffing)   file_previews (table preview)
    file_sweeper (expiry marking, purge of storage_purges rows; background loop in lifespan)   limited_worker (resource-limited subprocess launcher)
    image_worker (Pillow decode, orient, strip, resize; runs through limited_worker)   image_processing (host wrapper, concurrency cap)   media_history (image blocks, history rebuild, oldest-first replacement)
    workers/table_preview (CSV/XLSX preview worker)
    sandbox/fileops/ (kernel-side file tools, copied into the image: path resolver over /app/output then /app/data, read ledger,
                   readers, list/find/grep/inspect, write/edit, output manifest, validation, caps and quarantine; stdlib-only validators)
    file_switches (FileSwitches and resolve_file_switches: Document upload, attached library files, Document output; stored in agents.files, validated by agent_validation.normalise_files)
    document_import / google_drive / onedrive / cloud_connections / uploads
  alembic/versions/  linear migration chain
  unit_tests/        ~97 test files (pytest); fakes.py holds ScriptedChatModel for tool-calling tests
  deploy/            sandbox daemon systemd unit and env examples, Render env example
  seed.py, create_user.py

frontend/src/
  App.tsx            route tree
  api/               Axios wrappers per resource (activity.ts for the dashboard and logs; chatFiles.ts for chat file
                     metadata, preview bytes, table preview, download, Save to library)
  pages/             Activity (dashboard), ActivityLogs, Agents, Playground, ApiKeys(+Detail), Dashboard(workflows, deprecated), WorkflowEditor (deprecated),
                     ExecutionHistory (retired, replaced by ActivityLogs, kept unrouted),
                     Prompts, StructuredOutputs, Files, DataSources, Skills, ModelsPage (route /models; LlmProfilesPage retired, unrouted), Tools, Connectors, Login
  components/        agents/ (config dialog, pickers incl. LlmPicker provider-then-model, ReasoningControls (Thinking, Effort, Retry policy), AgentFileSwitches), models/ (provider connections, ModelRow with source lines, ReasoningLevelsEditor), activity/, apikeys/, files/, skills/, structured-output/,
                     tools/ (CodeMirror editor), ui/ (shared primitives, Spinner, Badge), flow/ (legacy canvas),
                     execution/, auth/, layout/, dashboard/ (legacy workflow list, WorkflowDeprecatedBanner)
  store/             Zustand (auth, workflow, execution, theme)
  lib/               activityFilters (URL-held filter state), chartColors, format, agentAccess, outputFormat,
                     repairLink (Activity Logs link to a repaired reply's session), googlePicker, constants, utils,
                     filePreview (preview and library type lists mirrored from the server, pinned by test_preview_type_parity.py)
  components/demo/  first-visit page guides and read-only feedback
  components/playground/  ThreadPane (live stream, expandable activity after answer confirmation, queued line, auto-repair eligibility, file chips and thumbnails, message-box attachments with paste and drop), ComposerAttachments (strip of pending files; hook `hooks/useComposerAttachments`, rules in `lib/chatUploads`), ActivityCard (tool cards with attempts,
                     unavailable card, files-not-delivered card), AttachmentChips, FilePreviewDialog and preview/ (image, PDF, text, table viewers), AgentResponseRenderer (Markdown | lazy OpenUI, Raw/Rendered), MarkdownRenderer,
                     OutputFormatSelector, RenderBoundary, openui/ (library, inspect: lead-in, malformed lines, orphans,
                     merge and prepareOpenUI; useOpenUIRepair hook; renderer; prompt drift test)
  hooks/             useBlobUrl (authenticated object URLs, revoked on close, lazy option) and older hooks
  types/

docker/              Dockerfile.backend, Dockerfile.frontend, Dockerfile.sandbox, sandbox-requirements.txt (fully pinned image libraries),
                     Dockerfile.sandbox-office (LibreOffice image: Calc, Writer, Impress, fonts-dejavu, reportlab; launcher uid 10001),
                     office/ (lo_launch.py launcher, package_lock.py, image_tag.py, trace_paths.py, build.sh),
                     office-packages.lock (exact installed package set)
scripts/             generate_fernet_key.py, generate_jwt_secret.py
run_mokinjay.sh      one-command local start (Redis, backend, Celery worker, frontend)
render.yaml          deployment blueprint for the Render API and static frontend
neon.ts, hello.ts    Neon infrastructure config (Postgres, `assets` bucket, starter `hello` function); root package.json holds its tooling
.kiro/                steering/ (these files), specs/ (Kiro-format requirements, design and tasks for shipped features), hooks/ (schema-parity check on model or migration save)
docs/                LOCAL-ONLY, gitignored (plans, specs, ADRs, manuals). Never push.
memory.md            local-only agent memory file (gitignored)
```

## Frontend routes

`/login`, `/dashboard`, `/logs`, `/agents`, `/playground`, `/keys`, `/keys/:keyId`, `/workflows` and `/workflows/:id/edit` (both deprecated and non-functional), `/prompts`, `/structured-outputs`, `/files`, `/data-sources`, `/skills`, `/models`, `/tools`, `/connectors`. Root and a successful login go to `/dashboard`. `/executions` redirects to `/logs`; `/llms` redirects to `/models`.


`/demo` provides passwordless guest entry and opens `/agents`. Custom MCP OAuth returns to `/connectors/mcp-callback`.

## API shape

- Internal REST under `/api/...`, workspace-scoped: `/api/workspaces/{workspace_id}/<resource>`.
- Demo sessions are issued by `POST /api/auth/demo`. Guest permissions and quotas are enforced in `middleware/demo.py`.
- Activity: `/activity/summary`, `/activity/logs`, `/activity/logs/{id}`, `/activity/sessions`, all taking the same filters (`from`, `to`, `tz`, `api_key_id`, `agent_id`, `source`, `model`).
- Playground OpenUI repair: `POST /playground/messages/{message_id}/openui-repair` with `{issues}`; returns the stored `openui_repair` object; 409 details `repair_in_progress`, `repair_attempts_exhausted`, `not_repairable`.
- Public API served under `/v1` (separate sub-app; Bearer `mk_...` key).
- Backend port is **8001**. A silent `/v1/models` stub on the main app exists to stop local AI tools probing it.

## Overloaded term

`"agent"` also names a legacy canvas node type in `engine/modules/agent.py`. It is unrelated to a workspace `Agent`. It is marked, not renamed.
