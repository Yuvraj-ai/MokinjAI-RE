---
inclusion: always
---

# Product: Mokinjay

Mokinjay is an **AI agent platform as a service**. Users build customized AI agents from a per-workspace resource library, then expose each agent as an API endpoint. External apps (chatbots, CRMs, dashboards) call that endpoint with an API key and get AI features without building an AI stack.

**The agent is the product.** The resource library feeds agent construction. API exposure is the delivery mechanism. The Playground chat exists to test agents. The visual workflow canvas is **legacy, deprecated and non-functional**: it stays in the code and the UI is marked as such, with running and creating workflows disabled. It is not the product.

Playground replies render as Markdown. Agents whose model has a context window of 200,000 tokens or more can also be asked for OpenUI (generated, interactive UI from a fixed component library) per message. The Playground starts each agent on OpenUI when its model is eligible and on Markdown otherwise; the user can switch per message. The 200,000 threshold is a product rule enforced on the server. An OpenUI reply with broken or missing parts is repaired locally first; if issues remain, the agent's model is asked once automatically for corrected parts (up to 3 attempts per reply, with a Retry button), and the correction is kept only if nothing that rendered before is lost. Repair runs cost tokens but are not counted as requests.

Files on a Playground message (uploads and files an agent generated) show as chips with their size and expiry date (30 days), and open in a preview dialog for images, PDF, text, Markdown, JSON, CSV and XLSX; other types are download only. Editors can save a chat file to the library. With an agent's Image upload switch on and a model that accepts images, a message can carry up to 10 images (10 MiB each; PNG, JPEG, WebP, GIF) and, with Document upload on, up to 10 documents. Uploads are checked and resized on the server and last 30 days; a message may be only images or files with no text.

Flow: build agent -> expose endpoint -> external app calls it with an API key.

Reasoning and tool activity remain visible until the runtime confirms the final answer. The Playground then folds the process into an expandable **Thought for…** summary.

## Public demo

Guests enter through `/demo` and receive an isolated read-only workspace with a
five-hour lifetime, page guides, and preconfigured examples. The default public
walkthrough is recorded: it seeds display-only model metadata and two sanitized
completed Playground runs (Compare April and May sales, Summarize the operations
notes) with supporting files, delegation/tool steps and execution links. It needs
no provider credentials and never calls a provider. Guests can browse agents,
settings, runs and the six sample files; every write, live chat, Quick Answers,
OpenUI repair, provider test/sync, connector test/OAuth and database check is
denied by the API. Live inference requires signing in with the user's own model
connection. The legacy live demo path is available only when `DEMO_MODELS` is
explicitly configured for internal testing. See
[public demo setup and limits](../../README.md#public-demo).

## Resource library (per workspace)

| Resource | Notes |
|---|---|
| System prompts | CRUD; token count computed on read with tiktoken `o200k_base`. |
| Models | Provider connections (OpenAI, Anthropic, Gemini, OpenRouter, Custom with base URL), each holding a list of models. OpenAI, Anthropic and Gemini connections need only a name and an API key: Test connection lists the key's models and saves every chat model with limits and prices filled in automatically (values show their source in the expanded model row); Sync models adds new models, refreshes untouched values and marks dropped ones retired. Custom connections keep manual model rows. Each model also records its Inputs: Text always, Image optionally (filled automatically for OpenAI, Anthropic and Gemini, editable with a checkbox on every connection). For Custom, test connection checks the key and base URL, then every model. Nothing is saved when the connection fails. When some or all models fail, the failed ones are saved only through Save anyway (all failed shows a no-usable-model warning). Fernet-encrypted keys. | OpenRouter connections need a name and an API key (checked against OpenRouter); models are added by OpenRouter ID and refused if OpenRouter does not list them, with limits, prices, inputs and reasoning levels filled from OpenRouter's public model list; Sync refreshes those values and retires IDs OpenRouter dropped. Each model can also list its Reasoning levels (Models page editor: which levels it accepts and the API value sent for each); hosted models are filled in automatically, Custom models start empty.
| Structured outputs | Field lists, `@Ref` composition, JSON Schema compiled on read. |
| Tools | Built-in (`@tool`, no sandbox) and user-defined Python (sandboxed). |
| Skills | Markdown packs, `@Skill` and `/Tool` references, progressive disclosure. |
| Connectors | Predefined MCP library and custom remote Streamable HTTP servers. Workspace editors can test and attach custom connectors or opt in to using them in their Playground chats. Custom OAuth uses a separate sign-in per person. |
| Files | Workspace file library (folders + loose files, 95 MiB uploads). Read by sandboxed Python. Library files are permanent. Files attached in a chat and files an agent generates are stored per session and expire after 30 days; a user can delete one earlier or Save it to the library, which copies it and keeps it permanently. |
| Data sources | External DB connections. Postgres, MySQL and MongoDB are queryable (read-only). ChromaDB is creatable but not queryable. |

Agents with Document output on run on the office image (LibreOffice, no network, no macros) and get three tools: `office_render` (pages of a document, workbook or presentation as images), `office_recalculate` (recalculate every formula in an xlsx or ods and list error cells) and `office_convert` (doc, xls, ppt to docx, xlsx, pptx). Recalculate and convert deliver a new file and name anything the round trip dropped; render works on a copy. Inputs are capped at 20 MiB. Encrypted files, PDFs, images, text files, unreadable archives and unsupported conversions are refused with a sentence before LibreOffice starts.

## Agents

An agent composes: model (+ params: temperature, max tokens, reasoning, stream, top_p, seed, stop), optional structured output, optional web search (Exa, Tavily, or provider-native), a source prompt (provenance only), tools, skills, connectors, files, data sources, three Files switches (Image upload, Document upload, Document output; all off by default), and subagents (cycles rejected). Composition is validated at run start. Nothing is frozen into a compiled column. In the agent dialog the model is chosen as Provider, then Model; a Thinking switch (when the model allows off) and an Effort select offer only that model's levels, and a Retry policy select (Default (Transient errors), Transient errors, All errors) controls how failed model calls are retried.

## Activity dashboard and logs

The dashboard (`/dashboard`) is the home page for every login. It reports, per workspace and time range: requests, token volume, success rate, spend, average latency, and cache hit rate (only when a provider reports caching). Panels: Top agents (rank by requests, tokens or cost), Top API keys, Usage by model (requests, tokens or cost), Requests by agent, Requests by outcome, Token breakdown, Prompt token caching. A first-run checklist replaces the empty state for a workspace that has never run anything.

Activity Logs (`/logs`, formerly Execution History) lists every run (API calls, Playground chats, workflow runs) with agent, key, source, model, status, tokens, cost, latency and time to first token, a detail drawer, and a Sessions tab. Both pages share one filter bar (API key, agent, source, model, plus status on logs), a time-range menu and a local/UTC toggle. Filters live in the URL query string so links carry them.

Honest-data rules: cache and reasoning figures appear only when a provider reported them. The model shown for a run is the snapshot taken when it ran; older runs fall back to the agent's current model and are marked.

## Public API

Workspace-scoped keys (`mk_...`, SHA-256 hashed, shown once). Each key has agent access: all agents (including ones created later) or an explicit set. A new key must be given an explicit choice; existing keys are "all agents". Access can be changed at any time, even after the key has been used, and applies from the next request. A disallowed or unknown agent returns 403 `agent_not_permitted`. Endpoints: `POST /v1/chat`, `GET /v1/agent`, `GET /v1/health`. The agent is named per request; the key's workspace is the boundary. Server-side chat sessions are stamped by key. Per-key rate limit (default 60/min, fails open if Redis is down) and credit limits (daily/weekly/monthly reset) are enforced before any model call. A run with attached files that cannot reserve sandbox memory waits in a per-workspace FIFO queue (max 2 minutes, max 20 waiting) and streams `queued` events with its position. Past either limit it fails with `error` `code: "sandbox_busy"` and `retry_after_s`; buffered `/v1/chat` returns HTTP 429 with `Retry-After`. Subagents do not queue; they fail fast as a tool error. While queued, the `/v1/chat` request holds its HTTP connection open for up to 2 minutes, so clients should set a read timeout above that. A refused turn leaves no user message and no new session behind, so a retry stores the turn once. A connector tool call that exceeds the 60 s ceiling is reported to the model as a tool error and is not retried. The queue is in-process, like the sandbox budget.

## Workspaces and roles

Multi-user workspaces with owner/admin/editor/viewer roles. Admin login also supports Telegram OTP.

## Deferred (do not build unprompted)

Personal OAuth for public API callers, publishable/browser keys, webhooks/SDKs, per-agent public docs pages, workspace analytics, a dedicated structured-output invoke endpoint, vector retrieval for files.
