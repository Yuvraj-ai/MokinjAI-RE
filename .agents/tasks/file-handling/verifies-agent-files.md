# Builder-verifies: agent Files switches (area h)

Start commit: 7de98d4f2f5c6a3ea7abd47774fd3fae10819951 (file tools tip). Area tip: 5b23af4.

| Item | How | Result |
|---|---|---|
| Alembic head (§9 item 1) | `alembic heads` before (Task 1) and after (Task 11) | one head; before `d9e2b6a4c8f1`, after `a3f7c1d9e582` |
| Migration on a scratch database | `createdb mokinjay_fh_verify`; `alembic upgrade head`, `\d agents` (files jsonb, nullable, no default), `downgrade -1`, `upgrade head`; `dropdb` afterwards | all succeed. Hosted `.env` database never used |
| Schema parity | `test_schema_parity.py` on `mokinjay_test` | pass |
| Audio and video stay out (§9 item 11) | `test_audio_and_video_are_rejected` (validation) | pass |
| Unconfirmed inputs give the sentence (h side of the item shared with area i) | `test_unconfirmed_hosted_model_gets_the_sentence`, `test_model_swapped_after_save_is_honoured` | pass |
| `/v1` unchanged (§5.2) | `test_v1_style_turn_with_persisted_switches_gets_no_file_features`, `test_public_router_untouched_by_agent_files`; mutation checks (resolver called without `file_features`; resolver name added to `public.py`) made them fail; `git diff 7de98d4 HEAD --name-only -- backend/app` filtered for `public\|api_key` | pass; filter prints nothing |
| Resolver reads the real column | `test_persisted_files_value_resolves_through_the_agent_row`; mutation check (resolver returns off) made it fail | pass |
| Malformed stored value | `test_revalidating_an_agent_with_malformed_files_does_not_raise`, `test_malformed_stored_value_reads_as_null_not_500`, `test_malformed_stored_value_runs_with_switches_off` | pass |
| Owner Q6 (no card, event or stored note) | `test_missing_image_input_adds_no_event_or_stored_note`; dialog test with text-only and image model | pass |

## Gates

- Backend baseline before the area: 2150 passed, 21 skipped, 0 failed (`-m "not docker"`, 75 docker deselected).
- Backend after: `./venv/bin/python -m pytest unit_tests/ -q -m "not docker"`: 2218 passed, 21 skipped, 0 failed. No standing `test_builtin_tools.py` failure occurred in this run.
- Frontend in the worktree: `npm test` 200 passed (26 files); `npm run build` ok (`tsc -b` clean); `npm run lint` 40 problems (39 errors, 1 warning), identical to main's baseline.
- No docker-marked test applies to this area. No `.env` read or written.
