# Requirements Document

## Introduction

Agents in Mokinjay run on many kinds of model connections: OpenAI, Anthropic and Gemini, OpenRouter, and Custom OpenAI-compatible gateways (for example AMD TokenLab). Before this feature, a model's thinking never reached the Playground for Custom connections, reasoning effort could not be set for Custom models, the agent dialog's model picker was one long list, and a model call that stalled mid-stream ended the whole turn.

This feature makes thinking visible and controllable, and makes model calls recover from transient failures. It covers four areas: reading thinking from every connection type, per-model reasoning levels, per-agent thinking and retry settings, and a provider-then-model picker.

## Requirements

### Requirement 1: Thinking reaches the runtime

**User Story:** As an agent builder, I want to see what the model is thinking while it works, so that I can understand and debug its behaviour whichever gateway serves the model.

#### Acceptance Criteria

1. WHEN a Custom connection streams thinking in `reasoning_content` or `reasoning` THEN the system SHALL pass it to the Playground as thinking text.
2. WHEN an OpenRouter connection streams thinking THEN the system SHALL pass it to the Playground as thinking text.
3. WHEN an OpenRouter agent runs a tool loop THEN the system SHALL send the earlier thinking back to the model unmodified.
4. IF a Custom connection is used THEN the system SHALL NOT send thinking back to the model.
5. WHEN any existing Custom connection is used after this change THEN the system SHALL keep working with the same requests apart from reading thinking.

### Requirement 2: Reasoning levels per model

**User Story:** As an agent builder, I want to state which reasoning levels each model accepts and the exact value sent for each, so that agents never send a value the gateway rejects.

#### Acceptance Criteria

1. THE system SHALL store, per model, an ordered list of reasoning levels drawn from the closed set `off, minimal, low, medium, high, xhigh, max`, each with an API value.
2. WHEN a level other than `off` has an empty API value THEN the system SHALL refuse the save with an error naming the level.
3. WHEN a level is listed twice or is outside the closed set THEN the system SHALL refuse the save with an error naming the problem.
4. WHEN `off` has no API value THEN the system SHALL send nothing that turns reasoning on.
5. WHEN a hosted model (OpenAI, Anthropic, Gemini) is saved THEN the system SHALL fill its levels from LangChain model data and record the source.
6. WHEN an OpenRouter model that supports reasoning is added THEN the system SHALL fill its levels from OpenRouter's catalogue and record the source.
7. WHEN a user edits a model's levels THEN the system SHALL drop the recorded source, and Sync SHALL NOT overwrite the edited levels.
8. WHERE a hosted model has no stored levels THE system SHALL keep offering the levels it offered before this change.

### Requirement 3: Per-agent thinking and effort

**User Story:** As an agent builder, I want a thinking switch and an effort choice in the agent configuration, so that each agent thinks as much as its task needs.

#### Acceptance Criteria

1. WHEN the selected model allows `off` THEN the agent dialog SHALL show a Thinking switch.
2. WHEN thinking is on THEN the agent dialog SHALL offer an Effort select listing exactly the model's levels other than `off`, plus "Model default".
3. WHEN an agent runs THEN the system SHALL send the chosen level's stored API value to the model.
4. IF an agent's level is not allowed by its model THEN the system SHALL answer a field error naming the allowed levels.

### Requirement 4: Provider, then model

**User Story:** As an agent builder with many connections, I want to choose the provider first and then its model, so that I can find the right model quickly.

#### Acceptance Criteria

1. THE agent dialog SHALL show a Provider select followed by a Model select limited to that provider's models.
2. WHEN two connections share a name THEN the Provider select SHALL show them as separate entries.
3. WHEN the provider changes THEN the system SHALL clear the chosen model.
4. WHEN an existing agent is opened THEN the system SHALL preselect its provider and model.

### Requirement 5: Model call retry policy

**User Story:** As an agent builder, I want failed model calls to be retried according to a policy I choose, so that a stalled stream or a brief outage does not end the user's turn.

#### Acceptance Criteria

1. THE agent dialog SHALL offer a Retry policy with the options "Default (Transient errors)", "Transient errors" and "All errors".
2. WHEN the policy is Default or Transient errors and a model call fails with a timeout, a connection error, HTTP 429 or 5xx THEN the system SHALL retry it up to 2 times with backoff.
3. WHEN the policy is All errors THEN the system SHALL retry any failed model call up to 5 times.
4. WHEN a model attempt fails after streaming some output THEN the system SHALL discard that attempt's text and thinking from the saved reply and from the live Playground view.
5. WHEN the provider sends a valid `Retry-After` within the configured maximum delay THEN the system SHALL wait that long before retrying.
6. WHEN a subagent's model attempt fails THEN the system SHALL leave the main agent's reply unchanged.
7. THE system SHALL keep tool call retries on their fixed transient-only rule.
8. THE public `/v1` API SHALL gain no new event types.
