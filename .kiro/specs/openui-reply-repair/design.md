# Design Document

## Overview

The OpenUI parser is the JavaScript `@openuidev/react-lang` library, so only the browser can parse and validate a program. The design keeps parsing in the browser and asks the server for one model call only when local repair is not enough. The browser then merges by name and keeps the result only if it is better.

Approaches considered:
1. **Local fixes only.** Free, but cannot recover content the model never wrote. Kept as the first step.
2. **A server-side Python OpenUI parser.** Duplicates a JavaScript library, and the two could disagree. Rejected.
3. **Local fixes, then a browser-triggered repair endpoint.** Chosen.
4. **A third-party autofix API.** Adds an outside service, a per-fix price, a key, and sends users' replies to a third party. Rejected.

## Architecture

```mermaid
sequenceDiagram
    participant B as Browser (OpenUIRenderer)
    participant S as Backend /openui-repair
    participant M as Agent's model
    B->>B: splitLeadIn -> dropMalformed -> placeOrphans -> inspect
    alt issues remain and reply completed
        B->>S: POST issues (capped, untrusted)
        S->>S: check role, status, attempts, staleness
        S->>M: one call, no tools (OpenUI rules + program + issues)
        M-->>S: corrected statements
        S-->>B: stored openui_repair {attempts, status, statements}
        B->>B: mergeStatements -> keep only if strictly better
    end
```

## Components and Interfaces

### Frontend (`frontend/src/components/playground/openui/`)

- `inspect.ts`
  - `dropMalformed(program)` removes statements with unmatched quotes or brackets, keeping the result only if it resolves more and leaves fewer unresolved names.
  - `mergeStatements(program, statements)` merges by name.
  - `prepareOpenUI` runs the whole pipeline.
- `useOpenUIRepair.ts` runs one automatic attempt per reply streamed in this browser, offers a Retry button with at most 3 attempts, and holds the "Fixing…" state.
- `OpenUIRenderer.tsx` shows the light repaired, skipped and fixing notes. The Raw view is unchanged.

### Backend

- `POST /api/workspaces/{workspace_id}/playground/messages/{message_id}/openui-repair` with `{issues}` requires the editor role. It returns the stored `openui_repair` object.
- `services/openui_repair.py`:
  - builds the repair messages: the OpenUI rules plus repair instructions in the system message, the program and the capped issues in the user message;
  - runs one model call with the agent's own model;
  - enforces attempts and staleness;
  - records the execution.
- `services/activity.py` applies an `IS_REQUEST` filter so repair runs count in tokens and cost but not in request metrics. Log rows carry `trigger_type` and a `repair {message_id, session_id}` link.

## Data Models

`chat_messages.openui_repair` (JSONB, nullable):

```json
{
  "attempts": 1,
  "status": "running | returned | failed",
  "statements": "t2 = ListItem(...)\nroot = Card([...])",
  "error": null,
  "execution_id": "..."
}
```

The message `content` is never modified. The repair execution uses `trigger_type = "openui_repair"`, and its `input_data` names the repaired message and session.

## Error Handling

- 409 details: `repair_in_progress`, `repair_attempts_exhausted`, `not_repairable`.
- A model failure stores the attempt as `failed` with the error and marks the execution failed. The endpoint returns the stored outcome, not a 5xx, so the browser can offer Retry.
- A `running` attempt older than 120 s is stale and marked failed when the next attempt starts.
- Unreported usage stays NULL. A late attempt never overwrites a newer one.

## Testing Strategy

- Backend tests:
  - role, status and attempt checks;
  - stale attempts;
  - concurrency (two attempts racing);
  - usage left NULL when the provider reports none;
  - activity aggregation (tokens counted, requests not).
- Frontend tests:
  - `dropMalformed` on the real seven-parts-lost reply;
  - `mergeStatements` placement and removal of dangling references;
  - the "strictly better" rule, which refuses a "fix" that deletes sections.
- A browser check on a scratch stack with a stub model serving a broken reply and a repair (good, failing and useless modes).
- The migration verified on a scratch database before being applied to Neon with a backup branch.
