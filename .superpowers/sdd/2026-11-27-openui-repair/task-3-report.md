# Task 3 report

## Implemented
- `app/services/openui_repair.py`: build_repair_messages, repair_openui_message (row lock FOR UPDATE, running + Execution committed before the model call, outcome written in a new transaction, 120 s stale rule, 3-attempt cap).
- Route `POST /messages/{message_id}/openui-repair` (editor), `OpenUIRepairRequest` schema.
- `MAX_OPENUI_CHARS = 200_000` defined in the service (did not exist before).
- Order of checks: not_repairable, repair_in_progress, repair_attempts_exhausted.

## TDD
RED: `pytest unit_tests/test_openui_repair.py -q` failed at collection (module missing). GREEN: 13 passed.
Full suite: 1381 passed, 13 skipped, 22 deselected, 0 failed (baseline 1368 + 13 new).

## Files
services/openui_repair.py, routers/playground.py, schemas/playground.py, unit_tests/test_openui_repair.py

## Concerns
- Concurrency test goes over HTTP with asyncio.gather (no R1 fallback needed).
- No model-timeout test (120 s); timeout path is a distinct error message only.
- No-model agents get 400.


## Final fix wave

Changes (`backend/app/services/openui_repair.py`):
- `execution.token_usage` and `execution.cost_usd` are written only when the reply carried `usage_metadata` (`reported` flag). A failed call or a reply without usage leaves both NULL.
- The message write-back is skipped when `message.openui_repair["execution_id"]` is not this attempt's execution id. This attempt's execution is still marked.
- Activity tolerates NULL `token_usage`: the aggregations use `coalesce(...)` on the JSON path and `_log_row` uses `row.token_usage or {}`. The chat runtime already produces such rows. Nothing was broken, so no Activity test was added.

Covering tests (`unit_tests/test_openui_repair.py`):
- `test_a_failed_call_leaves_usage_and_cost_empty`
- `test_a_reply_without_usage_leaves_usage_and_cost_empty`
- `test_a_late_attempt_does_not_overwrite_a_newer_one`

Commands and output:
- RED: `./venv/bin/python -m pytest unit_tests/test_openui_repair.py -q` gave `3 failed, 13 passed` (the three new tests failed).
- GREEN: `./venv/bin/python -m pytest unit_tests/test_openui_repair.py unit_tests/test_activity.py -q` gave `43 passed`.
- Full: `./venv/bin/python -m pytest unit_tests/ -q -m "not docker"` gave `1390 passed, 13 skipped, 22 deselected`.
