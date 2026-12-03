# Design Document

## Overview

Thinking, reasoning control and model retry are added to the existing agent runtime (`backend/app/services/agent_runtime.py`) and the agent and Models pages. The design follows two rules from the project steering: use official LangChain classes rather than hand-rolled clients, and keep backend validation authoritative.

Before building, we read how other harnesses handle the same problem. deepseek-harness and opencode both read the non-standard `reasoning_content` / `reasoning` fields themselves, because LangChain's `ChatOpenAI` drops them. deepseek-harness retries model requests only, never tool calls. We also ran small probe calls against the owner's AMD TokenLab gateway. They showed that thinking is off unless `reasoning_effort` is sent, that thinking streams in the `reasoning` field, and that a tool loop works without the thinking being sent back.

## Architecture

```mermaid
flowchart LR
    A[Agent dialog] -->|params.reasoning, params.retry_policy| B[agents table]
    M[Models page] -->|reasoning_levels per model| C[llm_profiles table]
    B --> R[stream_turn]
    C --> R
    R --> G[create_agent graph]
    G --> MW1[ModelRetryMiddleware]
    MW1 --> MW2[ModelAttemptNotifier]
    MW2 --> MW3[ReasoningDetailsRepair, OpenRouter only]
    MW3 --> LLM{Chat model}
    LLM -->|custom| D[ChatDeepSeek]
    LLM -->|openrouter| O[ChatOpenRouter]
    LLM -->|openai, anthropic, gemini| H[provider classes]
```

## Components and Interfaces

### Chat model per provider

- **Custom** connections build `ChatDeepSeek` with the connection's base URL. It copies `reasoning_content`, or OpenRouter-style `reasoning`, into `additional_kwargs`, where `_reasoning_delta` already reads it. Thinking is not sent back.
- **OpenRouter** is a new provider type built on `ChatOpenRouter`. Test connection checks the key with `GET https://openrouter.ai/api/v1/key`. Models are added by ID and checked against the cached public catalogue, with no completion probe. Requests carry `app_title="Mokinjay"`. `ChatOpenRouter` sends thinking back in tool loops.
- **`ReasoningDetailsRepair`** works around a LangChain streaming merge that string-concatenates repeated `reasoning_details` fields (for example `format: "unknownunknown..."`). It runs only on OpenRouter graphs and hands the model repaired copies, leaving the stored history unchanged.

### Reasoning levels

- `services/reasoning_levels.py` holds the closed level set, `normalise_reasoning_levels` (validator), `levels_from_langchain` and `OPENROUTER_LEVELS`.
- `capabilities_for(..., reasoning_levels=...)` prefers stored levels. A hosted row with none stored falls back to LangChain levels; a Custom row with none has no control.
- `reasoning_kwargs(provider, api_value)` returns `{}` for no value, `{"reasoning": {"effort": v}}` for OpenRouter and `{"reasoning_effort": v}` otherwise.

### Retry

- `model_middleware(policy)` in `services/agent_resilience.py` returns `ModelRetryMiddleware` (2 retries on transient errors, or 5 on any error) outside `ModelAttemptNotifier`.
- The notifier logs one warning per failed attempt, waits out a valid `Retry-After`, and dispatches the custom event `model_attempt_failed`.
- `stream_turn` records where each main-model attempt's output starts. On the event it truncates the text and thinking back to that mark, and in the Playground only it emits `attempt_reset`. Nested (subagent) events are ignored.

### Frontend

- `ReasoningLevelsEditor` in the expanded model row: a switch, Level and API value rows, a trash button per row, and Add level. It uses the existing `Switch`, `Select`, `Input` and source-line styles.
- `LlmPicker` becomes a Provider select (grouped by `connection_id`) and a searchable Model list.
- `ReasoningControls` provides the Thinking switch, the Effort select and the Retry policy select.
- `ThreadPane` handles `attempt_reset` by truncating the live bubble.

## Data Models

- `llm_profiles.reasoning_levels` (JSONB, nullable): `[{"level": "off", "api_value": null}, {"level": "high", "api_value": "high"}]`. NULL means never set; `[]` means the user switched levels off.
- `metadata_sources` gains the source group `reasoning`.
- `agents.params` gains `retry_policy` (`transient` or `all`; absent or `default` means the platform default). `params.reasoning` stays the level name.

## Error Handling

- An invalid level list returns 400 naming the level. An agent level outside the model's levels is a field error listing the allowed levels.
- An OpenRouter ID not in the catalogue returns 400 naming the ID. An unavailable catalogue returns 400 and changes nothing.
- Editing a connection keeps a retired model retired: only Sync retires or revives a model.
- A model failure that exhausts the policy surfaces as today's turn error; the failed attempts' partial output is never saved.

## Testing Strategy

- Test-first for every backend change.
- A dependency check across the full suite after bumping `langchain-core` to 1.8.5, which `langchain-openrouter` 0.3.0 needs without downgrading pydantic.
- Tests for each Review Focus case:
  - a hosted row without stored levels;
  - two connections with the same name;
  - a retry after tokens have streamed;
  - an agent whose model lacks its level;
  - a model retired by Sync.
- A real `create_agent` + `astream_events` run proving that the custom event arrives between two model starts.
- Browser checks on a scratch stack with a stub gateway that streams `reasoning`.
- A live OpenRouter tool loop on a free model: 7 serializer warnings before the reasoning-details repair, 0 after.
