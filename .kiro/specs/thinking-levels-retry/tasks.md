# Implementation Plan

- [x] 1. Custom connections run on ChatDeepSeek
  - Map the `custom` provider to `deepseek` in `_PROVIDER_TARGET`; pin `langchain-deepseek==1.2.0`.
  - Test that the model class is `ChatDeepSeek` with the connection base URL, and that a streamed `reasoning` delta lands in `additional_kwargs["reasoning_content"]`.
  - _Requirements: 1.1, 1.4, 1.5_

- [x] 2. Add the `reasoning_levels` column and its validator
  - `services/reasoning_levels.py` with the closed level set and `normalise_reasoning_levels`; migration adding `llm_profiles.reasoning_levels`; migration checked up, down and up on a scratch database.
  - _Requirements: 2.1, 2.2, 2.3, 2.4_

- [x] 3. Save, fill and sync levels; capabilities read them
  - Custom rows take submitted levels; hosted rows are filled from LangChain with source `reasoning`; an edit drops the source; Sync refreshes sourced or never-set rows.
  - `capabilities_for` prefers stored levels and keeps the LangChain fallback for hosted rows.
  - _Requirements: 2.5, 2.7, 2.8_

- [x] 4. Send the chosen level's API value
  - `reasoning_kwargs` and the API value lookup in `build_chat_model`; field error naming the allowed levels.
  - _Requirements: 3.3, 3.4_

- [x] 5. OpenRouter provider
  - [x] 5.1 Bump `langchain-core` to 1.8.5; add `langchain-openrouter==0.3.0` and `openrouter==1.3.230`; run the full suite.
  - [x] 5.2 Key check with `/api/v1/key`; models by ID checked against the catalogue; values and levels filled with source `openrouter`; Sync retires missing IDs and never deletes.
  - [x] 5.3 `ChatOpenRouter` runtime with `app_title="Mokinjay"`; capability tables updated.
  - [x] 5.4 Editing a connection keeps a retired model retired.
  - _Requirements: 1.2, 1.3, 2.6_

- [x] 6. Model retry policy
  - `model_middleware` with `ModelRetryMiddleware` and `ModelAttemptNotifier`; `retry_policy` validation.
  - `stream_turn` drops a failed main-model attempt's output and emits `attempt_reset` in the Playground only; subagent events are ignored.
  - _Requirements: 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8_

- [x] 7. Models page: reasoning levels editor and OpenRouter connections
  - `ReasoningLevelsEditor` in the expanded model row; OpenRouter in the provider list with typed model IDs, no Base URL field and Sync.
  - _Requirements: 2.1, 2.7_

- [x] 8. Agent dialog: provider then model, thinking, effort, retry policy
  - `LlmPicker` Provider and Model selects grouped by `connection_id`; `ReasoningControls`; `ThreadPane` handles `attempt_reset`.
  - _Requirements: 3.1, 3.2, 4.1, 4.2, 4.3, 4.4, 5.1_

- [x] 9. Repair OpenRouter reasoning details before each model call
  - `ReasoningDetailsRepair` middleware on OpenRouter graphs; verified live (7 warnings before, 0 after).
  - _Requirements: 1.3_

- [x] 10. Update steering docs
  - Conventions, product, tech and structure describe reasoning levels, Custom on ChatDeepSeek, OpenRouter and the retry policy.
