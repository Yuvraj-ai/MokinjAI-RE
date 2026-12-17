# Mokinjay — Kiro Pro+ one-shot work

The project owner attributes Mokinjay's initial implementation to a one-shot build using the Kiro Pro+ subscription.

## Platform and workspace foundations

Mokinjay lets a team assemble AI agents from shared workspace resources, test them in the Playground, and expose them to external products through a public API. The React and TypeScript frontend uses Vite, Tailwind CSS v3, and Zustand. It provides the workspace shell, navigation, forms, shared UI components, light and dark styles, and accessible dialogs. FastAPI serves the API. SQLAlchemy, Alembic, and PostgreSQL provide persistence, with Redis used for public API rate limiting.

Workspace roles are owner, admin, editor, and viewer. Human users sign in with email and password, and administrators can also sign in through Telegram OTP. Server-side sessions support revoking logout and background pruning. Execution WebSocket subscriptions check membership in the execution’s workspace. The seed command can recreate the initial account and workspace idempotently. PostgreSQL is the single application database backend, and Alembic manages its schema. The backend uses port 8001 for local development. Repository hygiene checks prevent an incomplete gitlink from breaking fresh clones.

## Prompts, structured outputs, and models

- **System prompts.** Users save and reuse workspace prompt templates. The library displays token counts calculated with tiktoken's `o200k_base` encoding. Agents keep their own system prompt text and source prompt provenance.
- **Structured outputs.** A named definition stores a canonical field list. Fields can reference another definition with `@Name`, and pasted schemas can be converted into fields. The compiler resolves dependencies into JSON Schema, checks for missing references and cycles, and propagates referenced definition renames. Agent runs resolve the selected definition against the workspace's stored resources.
- **Provider connections.** A connection groups multiple models under one credential. OpenAI, Anthropic, and Gemini can discover supported models from the configured account. OpenRouter validates model IDs against its catalogue and fills in metadata. Custom connections support a base URL and manually entered models. Connection testing checks credentials, and connection-level failure prevents a save. Where applicable, the user can explicitly keep individually failed model rows with Save anyway.
- **Model catalogue and capabilities.** Stored model metadata covers context limits, pricing, text and image inputs, and supported reasoning levels. The Models page displays metadata provenance. Sync adds new models, updates automatically managed values, and retires models that disappear. Provider keys are encrypted with Fernet. The agent editor chooses provider first, then model, and exposes the thinking toggle and effort options the chosen model supports. The runtime sends the configured API value and applies the agent's model retry policy.

## Tools, skills, connectors, and data sources

- **Tools.** Built-ins run on the host. Workspace-authored Python tools run in a sandbox, with input schemas derived from their functions. The Tools editor uses CodeMirror for editing Python. An agent gets the tools selected in its configuration. In sandboxed tool code, `ctx` is provided in the execution namespace and exposes offline resources such as staged files and scratch space.
- **Skills.** Reusable Markdown instruction packs can refer to other skills with `@Skill` and tools with `/Tool`. A run can load a skill on demand, keeping its starting context smaller. References resolve both registered built-ins and workspace tools.
- **Connectors.** The workspace enables instances from a predefined MCP catalogue. The builder supplies credentials, and the runtime exposes the selected connectors' tools to the agent. Connector and external-service calls run outside the offline Python sandbox.
- **Data sources.** The Data Sources page stores external connection records and provides schema inspection. Agents receive a per-source table or collection allowlist. PostgreSQL and MySQL support guarded read-only SQL, and MongoDB supports bounded find operations. Host-side query and describe tools enforce the attachment policy. The schema endpoint bounds returned metadata, caches results briefly, and checks destinations before connecting. Queries run with time and output limits. Connections with active agent attachments are protected from deletion. ChromaDB records can be configured, and query execution for them is deferred.

## File library, chat files, and document tools

The Files page holds permanent workspace documents in folders or as loose files, with uploads up to 95 MiB. Agents can attach selected files and folder snapshots with per-file exclusions. The same import pipeline serves per-user OneDrive OAuth and Google Picker imports. Storage uses a common filesystem and S3-compatible interface. The sandbox stages selected documents read-only in `/app/data` for Python and file tools. Vector retrieval remains deferred.

The agent editor has separate switches for image uploads, document uploads, and document output. In the Playground, people can attach, paste, or drop files and can send a turn with attachments alone. Image uploads require a compatible model. A resource-limited worker validates and resizes a metadata-free model copy while retaining the original. The runtime sends standard image content blocks and can replace older images with a note as the context approaches its threshold.

Document-output agents can read, list, search, inspect, create, and edit files and use Python with a persistent output directory for the run. Format guides cover XLSX, DOCX, PPTX, and PDF. The office sandbox image adds LibreOffice tools for rendering pages to images, recalculating spreadsheet formulas, and converting supported legacy Office formats. The office process is confined and warns about features lost when it rewrites a file.

The Playground shows uploaded and generated files with size, preview, download, and expiry information. Image, PDF, text, Markdown, JSON, CSV, and XLSX previews have dedicated views. Eligible editors can save a persistent copy to the workspace library. Chat files expire after 30 days, and background purge processing handles expired objects and stored versions. Public API chat uses its own text interface.

## Agent composition and runtime

Agents combine a model and sampling settings with a system prompt, optional structured output, web search, tools, skills, connectors, files, data sources, and subagents. The configuration dialog presents model parameters and separate controls for the prompt and attached resources. Workspace-scoped options and server-side checks protect the configuration when resources are edited or removed. The runtime validates the composition against the workspace, including subagent cycle checks. Web search can use Exa, Tavily, or a supported provider's native search. Playground and API runs share the execution service.

Docker sandboxes start on demand, cap resource use, and run without network access. Local execution also has a subprocess backend. A remote sandbox daemon can run Docker jobs on a separate host through signed HTTP requests. Workspace memory reservations protect concurrent runs. A file-backed run can queue for up to two minutes, with at most 20 waiting in the workspace queue. A busy refusal allows the turn to be retried without leaving a duplicate message. Transient tool failures can retry and other tool failures are surfaced to the model. Model retries discard failed attempts' partial output. Agent runs allow up to 150 tool rounds.

## Playground and external API

The Playground lets users select an agent, manage chat sessions, stream replies, and inspect the model and tool activity. Markdown is available for every model. Agents with a stored context window of at least 200,000 tokens can also use OpenUI for an interactive reply. The browser repairs common formatting problems first. When an issue remains, it can ask the model for corrected statements and keep the correction only if the previously rendered material still renders.

External apps use a workspace API key with `POST /v1/chat`, `GET /v1/agent`, and `GET /v1/health`. The caller selects the agent on each request. The key grants access to all workspace agents or a selected set and supports expiry, disablement, revocation, spend limits, and rate limits. Keys are shown once and stored as hashes. Conversation IDs are tied to the issuing key. Chat supports buffered and streaming responses with a stable public error format.

## Activity and operational groundwork

The Activity dashboard is the workspace home. It shows request volume, success rate, usage, latency, and estimated spend by agent, API key, or model. Token breakdowns and cache figures use provider-reported data where available. Activity Logs record runs and provide filters, run details, session links, and model snapshots. OpenUI repair has its own log category and contributes usage and cost. The code also includes a legacy workflow engine that validated directed acyclic graphs, ran nodes in dependency order, and recorded execution traces.

The repository includes a Render deployment configuration, PostgreSQL migration setup, S3-compatible storage integration, and a remote sandbox deployment runbook. Those assets document the deployment topology. The Workflows canvas and engine remain in the source, and the UI marks the canvas deprecated with creation and execution disabled. The agent builder, Playground, and public API are the active product surfaces.

## Updates in the current repository

- **Custom MCP connectors** extend the predefined catalog with public HTTPS Streamable HTTP servers. LangChain MCP adapters discover and call tools. Workspaces can use an API key, and individuals can sign in with OAuth. Users can opt in to these tools in their Playground chats.
- **Playground activity summary** groups reasoning and tool activity once the runtime confirms the final answer. Visitors can expand the row to inspect individual steps.
- **Public demo** gives guests temporary read-only workspaces with first-visit guides, two starter agents, six sample files, protected examples, and two sanitized recorded Playground runs. The default walkthrough needs no provider credentials, stores no API key and never calls a provider; an operation allowlist denies every write, live chat, repair and external action. The legacy live path is available only when `DEMO_MODELS` is explicitly configured for internal testing. The backend enforces guest permissions and five-hour expiry. The [README](README.md#public-demo) documents setup and activation.
