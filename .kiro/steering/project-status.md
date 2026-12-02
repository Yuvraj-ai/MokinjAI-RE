---
inclusion: auto
name: project-status
description: Current feature status, known gaps, and what is shipped vs deferred in Mokinjay. Use when planning work, judging whether something already exists, or checking known issues.
---

# Project status

## Phases

1. **Resource library** — complete.
2. **Agent runtime and sandbox** — complete.
3. **Agent creation, Playground, public API exposure** — complete.

The earlier Phase 3 design specs were voided by the owner. They are research records only, never to be built from. The shipped design came from the later agent-creation plan, Playground spec, and API-keys spec.

## Shipped

Sessions, PostgreSQL-only, structured outputs, LLM profiles, prompt token counts, repo hygiene guards, workspaces, legacy workflows and engine (deprecated, see below), executions, auth/RBAC, tools, skills, seed script, connectors, file library (replaced the original Knowledge Base), data sources (Postgres, MySQL, MongoDB find-only), Docker sandbox, agents, Playground, API keys with public `/v1`, remote sandbox host (InstaBox daemon), S3-compatible object storage, Render deployment config (used by the earlier repository; this one is not deployed), and cloud file import (OneDrive OAuth per user, Google Picker) through one `import_document()` path.

## Workflows (deprecated, non-functional)

The Workflows feature (`/workflows`, `/workflows/:id/edit`, the sidebar "Workflows" item) is deprecated and non-functional. The sidebar item carries a Deprecated badge, both pages show a warning banner, and the New Workflow and Run buttons are disabled. The code (pages, `components/dashboard`, `components/flow`, backend `engine/`) stays in place and is not renamed; the frontend only marks it. Do not build on it.

## Models page (provider connections)

Built and verified in a browser against a scratch database. `/models` (sidebar "Models"; `/llms` redirects) manages provider connections that each hold many models, via the `/llm-providers` API. Test connection checks the key and base URL, then every model; a failed connection saves nothing and failed models save only through Save anyway. The runtime reads the key and base URL from the connection, and the agent picker shows `<connection> · <model>`. The old `/llm-profiles` write endpoints answer 410.

### Model catalogue

OpenAI, Anthropic and Gemini connections take a name and an API key. Test connection lists the key's models and saves every chat model with limits and prices from the provider, OpenRouter (backend-only fetch, at most daily, no key sent) and LangChain cards. Each value group shows its source as very small light text in the expanded model row. Models with no known context window get 120,000, flagged as not confirmed. Sync models adds, refreshes untouched values and marks dropped models retired. Custom connections are unchanged. Not built: OpenRouter per-host prices, conditional prices, a catalogue for Custom connections.

### Model Inputs

Each model records what it accepts: Text always, Image optionally (`llm_profiles.input_modalities`). For OpenAI, Anthropic and Gemini the value is filled on Test connection and Sync from the provider's list (Anthropic reports image input), then OpenRouter, then the LangChain card; a model no source answers is text only and marked "inputs not confirmed" until Sync or an edit. The expanded model row has an Image input checkbox for every connection and shows the source as small light text. The value is exposed as `capabilities.input_modalities` on agents. The migration is not applied to the Neon database.

### Chat image upload

The Playground message box takes images (and documents) through an attach button, paste and drop. Images go through a resource-limited Pillow worker (pixel cap, content check, EXIF-transposed, metadata-free model copy, longest side 2,000 px); the original is stored untouched next to it. An image-capable model receives the images as standard content blocks, and later turns resend earlier images. Near the model's compaction threshold the oldest images are replaced by a short note, oldest first; the new turn's images never are. Sent chat documents and generated files of the session are staged read-only into `/app/data` (the 20 newest, with a note when older ones exist). Everything is behind the agent's Files switches and the Playground only; `/v1` is unchanged. Known limits: PNG, JPEG, WebP and GIF only (first frame; no HEIC, audio or video); only images are replaced near the threshold, text compaction is not built; the default 85 tokens per image undercounts real cost and is a setting (`IMAGE_TOKENS_ESTIMATE`, per provider override); live token measurements were not run with a real key.

The migration that adds `llm_profiles.metadata_sources` is applied to the Neon database. Models saved before it have no sources, so their values count as user-entered; Sync fills only prices still at 0. A Neon branch `backup-before-model-catalog-migration` holds the data from before it.

The migration (two revisions) is applied to the Neon database: each existing profile became a model under its own connection, and every agent kept its model. A Neon branch `backup-before-models-migration` holds the data from before it.

## Activity dashboard, Activity Logs, key agent access

Built and verified in a browser against a scratch database: dashboard as home, empty and populated states, logs with detail drawer and sessions, shared filters held in the URL, key Activity and Logs buttons, per-key agent access (create, edit after use, enforcement on `/v1`). The schema change for this work is a migration that adds execution telemetry columns, `api_keys.all_agents`, and `api_key_agents`. It is applied to the Neon database.

Not built: Trends and Explore tabs, Guardrails, live mode, export, reasoning tokens shown unless a model reports them.

## Playground output formats (Markdown and OpenUI)

Built and verified in a browser against a scratch database with a stub OpenAI-compatible model. Replies render as GitHub-flavoured Markdown for every model. OpenUI (thesysdev OpenUI Lang, React renderer) is offered when the agent's LLM profile has a stored context window of at least 200,000 tokens (model-card value for known models, user-typed for custom ones). The choice is per turn, held in page state, and starts on OpenUI for an eligible agent (frontend only, `preferredFormat` in `lib/outputFormat.ts`); the reply's format is stored on `chat_messages.output_format` (NULL reads as Markdown). That column comes from a migration applied to Neon. The public `/v1` API is unchanged and always Markdown.

Not verified against real providers yet: how reliably each model writes valid OpenUI.

Local repairs of model output, done in the renderer: a short lead-in sentence before `root =` is split off and shown above the UI; a statement with an unclosed quote or bracket (never `root`) is left out and reported as malformed, so the statements after it still render; components a reply defines but never places (OpenUI calls them orphans and does not render them) are inserted into `root` after the heading they follow. Every repair is listed under the reply, and Raw shows the reply as written. The OpenUI rules also tell the model to place every component and start with `root =`.

Model repair: when a completed OpenUI reply still has issues after local repair, the Playground asks the agent's own model for corrected statements (`POST .../playground/messages/{message_id}/openui-repair`, editor role, no tools). It runs once automatically for a reply that finished streaming in this browser; reopened sessions offer a `Retry repair` button instead. At most 3 attempts per message; 409 details are `repair_in_progress`, `repair_attempts_exhausted` and `not_repairable`; a `running` attempt older than 120 s is stale. The latest attempt is stored in `chat_messages.openui_repair` (JSONB) and `content` is never changed. The browser merges the statements by name on every render and keeps the merge only when it has fewer issues and every statement that rendered before still renders, so a "fix" that deletes sections is refused. Each repair is its own execution (`trigger_type = "openui_repair"`, source `playground`): its tokens and cost count on the dashboard, it is not counted as a request, and Activity Logs label it `Repair`. A failed repair, or one whose provider reports no usage, leaves tokens and cost empty rather than zero. A late attempt never overwrites a newer one. The `chat_messages.openui_repair` migration is applied to Neon. Known gaps: a 409 `repair_in_progress` from another tab shows "Fixing…" until the session is reloaded (there is no polling); a repair cut off by a client disconnect stays `running` in Activity until the next attempt finds it stale.

## Fail-safe runs

A failing tool or component does not end a run: transient tool errors are retried, other tool errors go back to the model, and components that cannot load are skipped and reported to the model and the activity stream. Sandbox contention queues per workspace (2 minutes, 20 waiting) and then fails with `sandbox_busy` (429 on buffered `/v1/chat`). A connector tool call that exceeds the 60 s ceiling is reported to the model and is not retried. A run refused as busy stores nothing: its user message, and the chat session when that turn created it, are removed. Fail-safe runs added no migration. Verified in a browser against a scratch database with a stub model (retry attempts, failed tool, missing file, queued run). Details are in conventions and product.

Chat uploads and the generated-file store (server side): `chat_files` and `storage_purges` tables, chat upload route, `chat-files` router (metadata, download, table preview, Save to library, delete), session delete marks files, a background sweeper expires files after 30 days and purges every stored version, library and workspace deletes go through `storage_purges`, and a lifecycle CLI applies the B2 backstop rules. Pending areas: frontend, image processing and the chat image path. Agents on the Playground can read and write files through guarded file tools (`read_file`, `list_files`, `find_files`, `grep_files`, `inspect_file`, `write_file`, `edit_file`) and `execute_python`; with Document output on, `/app/output` persists for the whole run, and at run end valid files are stored for 30 days and reported as `files_delivered` and `files_not_delivered` activity events. The Playground shows each message's chat files (`attachments` on session messages, one query per session) as chips with size, expiry, Preview, Download and Save to library (editors only, library types only), image thumbnails on user messages, and "no longer available" for expired or deleted files; a live `files_delivered` event shows chips before the session reloads, and `files_not_delivered` shows a warning card. The preview dialog shows images, PDF (browser viewer in an unsandboxed blob frame, only for an `application/pdf` response), text, Markdown and JSON (text over 1 MiB is not fetched) and CSV/XLSX tables; DOCX, PPTX, SVG and HTML are download only. The chat composer (attach, paste, drop, `attachment_ids`) is not built yet (area i). Each agent carries three Files switches (Image upload, Document upload, Document output) in `agents.files` (NULL means all off), set in the agent config dialog under Files and validated on write. The chat upload route refuses an upload with `document_upload_off`, `media_upload_off` or `media_type_not_supported` (the switch is checked before the model's inputs). A Playground run for an agent with Image upload on and a model that cannot read images adds one sentence to the system prompt; the dialog and the chat show no note for that case. Agent duplication does not exist, so nothing copies `files`. Those agents also get `file_format_guide` (xlsx, docx, pptx and pdf instruction packs with common rules appended, in `services/file_guides/`; an unknown format is answered as text; office wording renders only when the office image selects it) right after `execute_python`; the office tools are not built. The public `/v1` API never gets file features.

Office image (file handling area d): shipped. LibreOffice image with a pinned package lock, confined launcher, `office_render`, `office_recalculate` and `office_convert`, `exec_as` on Docker, subprocess, Instabox and the daemon, image selection and memory sizing for Document output agents. Owner actions: build the image on each sandbox host (`bash docker/office/build.sh 1`) and update the daemon before enabling Document output; confirm the production kernel (6.12 or newer for Landlock ABI 6) and LSM, then set `SANDBOX_OFFICE_CONFINEMENT=required` on the daemon host; decide the LibreOffice rebuild cadence; set `kernel.io_uring_disabled=2` only after checking other users of it.

## Next piece (agreed, not started)

- **Playground timeline.** Replace the single thinking card above the reply with one ordered timeline: short status lines from the model between steps, each tool call as a labelled step, thinking in place as a collapsed headline, a clean final answer, and a summary header that folds the process ("Created 2 files and 33 more steps"). It starts with its own design discussion. Already decided: headlines come from prompting the agent for a one-line status before each step, raw thinking collapsed beneath, fallback "Thinking" plus the first sentence of the reasoning; build only from the existing Playground UI (ActivityCard, ThinkingCard, TextShimmer, current tokens and sizes). Today a message stores one `reasoning` string and the Playground discards text written before a tool call (`emit_content_reset=True`). Research and open questions are in the local decision log `docs/superpowers/specs/*agent-timeline-decisions.md`.

## Known gaps (open)

- A tool card that failed on every attempt reads "Called X after N attempts"; only its red icon marks the failure.
- If the cleanup write after a busy refusal fails, the client does not receive the `sandbox_busy` event.
- Three documents copied from the earlier repository's Supabase into Neon have no bytes in Neon storage (they exist only in that deployment's B2 bucket). Runs that attach them report them as unavailable.
- The Playground's waiting line can linger briefly after Stop or an early error until the session refetches.
- The sandbox queue is in-process; with several API workers each has its own queue.
- Sandbox hardening flags (capabilities, pids and ulimits, hardened tmpfs, environment allow-list) and host-side output caps are shipped; the model-visible output caps arrive with the file tools. A remote sandbox host needs a Docker CLI that accepts these flags.
- The public `/v1` buffered response concatenates text from every model step, including narration before a tool call; the persisted message keeps only the final step.
- The OpenUI packages declare `zustand@^4` as a peer; a package.json override runs them on the app's zustand 5. Re-check after upgrading them.
- Test suite is not fully green: a small number of `@tool` decorator tests in `test_builtin_tools.py` fail (reproduce when the file runs alone).
- Legacy canvas: `knowledge` node exists in UI only (not in backend `ModuleRegistry`); canvas offers Gemini but the engine Agent node supports only OpenAI and Anthropic (returns an explicit unsupported-provider error).
- Execution WebSocket manager has no publishers; `useWebSocket` is defined but never mounted. Runs are synchronous; the Celery path is unused.
- `frontend/src/types/nodes.ts` is dead code (marked, not deleted).
- Agent duplication does not copy data-source attachments.
- OpenRouter: `ReasoningDetailsRepair` works around a langchain-core streaming merge that concatenates repeated `reasoning_details` fields (for example `format`); remove it once LangChain fixes the merge.
- ChromaDB connections are creatable but not queryable.
- Vector retrieval for files is undesigned and deferred.
- Office image: no Basic engine or macros by design; headless LibreOffice does not refresh external links; recalculate and convert rewrite the file through LibreOffice and can drop shapes or slicers (named in the result); the 20 MiB input cap leaves the 128 MB `/app/office` tmpfs tight for the largest workbooks; the pinned LibreOffice had open CVEs in the Debian tracker at build time; the image is about 1.25 GB.
- File store: DOCX and PPTX have no preview (415); chat files expire after 30 days; a deleted or expired file keeps a tombstone row; files of a deleted workspace are purged by the sweeper and anything it misses relies on the B2 lifecycle rules. The B2 lifecycle shape and version deletes are verified against a fake client only, not a live bucket. Folder delete in the library still hides without removing old versions.

## Nothing is waiting on the user

No pending decisions. Do not re-propose the voided specs. Do not invent API-exposure directions; ask.

## Deployment and database

This repository has no deployment. Pushing it deploys nothing.

Database and storage: a Neon project (`mokinjay-sg`, region AWS Singapore `aws-ap-southeast-1`, branch `main`; `neon.ts`: Postgres, an `assets` Object Storage bucket, a starter `hello` function). The repo-root `.env` points at it, and it is at the latest migration. It holds a one-time copy of the earlier repository's Supabase data; Supabase is left untouched.

`deployment.md`, `render.yaml` and `backend/deploy/` record how the earlier Mokinjay repository was deployed (Render static site and API, Supabase Postgres via session pooler, Backblaze B2 uploads, a sandbox daemon on an InstaBox VM reached by `InstaboxBackend` over HMAC-signed HTTP). They are reference for a future deployment of this repository, not a live setup. No secrets belong in the repo.
