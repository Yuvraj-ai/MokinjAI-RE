# Implementation Plan

- [x] 1. Local repair in the browser
  - `dropMalformed` in `inspect.ts`, run after `splitLeadIn` and before `placeOrphans`, only when the reply is not streaming; issue text "was malformed and left out".
  - Tests on the real seven-parts-lost reply, and that a broken `root` keeps the original.
  - _Requirements: 1.1, 1.2, 1.3, 1.4_

- [x] 2. Repair storage and endpoint
  - [x] 2.1 Migration adding `chat_messages.openui_repair` (JSONB), in schema parity with the models.
  - [x] 2.2 `services/openui_repair.py`: repair messages, one model call with no tools, attempt limit of 3, 120 s staleness, issue caps (50 items, 300 characters each, user message only).
  - [x] 2.3 Router endpoint with the editor role and 409 codes `repair_in_progress`, `repair_attempts_exhausted`, `not_repairable`.
  - _Requirements: 2.1, 2.2, 2.5, 2.6, 2.7, 2.8_

- [x] 3. Activity accounting
  - `trigger_type = "openui_repair"` executions; `IS_REQUEST` filter so repairs count in tokens and cost but not requests; logs labelled "Repair" with an "Open session" link.
  - _Requirements: 4.1, 4.2, 4.3_

- [x] 4. Merge and render
  - `mergeStatements` and `prepareOpenUI`; keep the merge only if it has fewer issues and nothing that rendered before is lost; Raw view untouched.
  - _Requirements: 3.1, 3.2, 3.3, 3.4_

- [x] 5. Automatic trigger, Retry and notes
  - `useOpenUIRepair`: one automatic attempt per reply streamed in this browser, Retry button while attempts remain, "Fixing…" / "repaired" / "skipped" notes.
  - _Requirements: 2.3, 2.4, 4.5_

- [x] 6. Final fixes from review
  - Unreported usage stays NULL rather than zero; a late attempt never overwrites a newer one.
  - _Requirements: 4.4_

- [x] 7. Apply the migration to Neon
  - Backup branch first, then `alembic upgrade head`, then a row count check.
