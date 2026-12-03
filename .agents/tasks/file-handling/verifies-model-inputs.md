# Builder-verifies: model Inputs (area g)

Start commit: 69ad8cee4032cea22e6c30395506562edbc22730 (sandbox hardening tip).

| Item | How | Result |
|---|---|---|
| Alembic head and model-catalog merge | `alembic heads` before (Task 1) and after (Task 11) | one head; before `b5d1f7a2c9e4` (the model-catalog chain), after `c4a9e1f7b3d6`; `test_the_chain_has_one_head` |
| Migration on a scratch database | `createdb mokinjay_fh_verify`; upgrade head, downgrade -1, upgrade head; dropped afterwards | all succeed. Hosted `.env` database never used |
| Migration data step | `test_upgrade_flags_hosted_rows_and_keeps_existing_keys`, `test_upgrade_leaves_custom_rows_unflagged`, `test_downgrade_restores_the_blobs_and_drops_the_column` (scratch DB `mokinjay_test_inputs`) | pass |
| Schema parity | `test_schema_parity.py` on `mokinjay_test` | pass |
| Provider list image field | Anthropic Models API reference fetched (`platform.claude.com/docs/en/api/models/list`): `capabilities.image_input.supported` | parsed; OpenAI and Gemini list items carry no modality field and stay unknown |
| Three-way merge with a real key | no `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` in the environment | not run with a real key. Offline sample through the live OpenRouter catalogue (472 entries) and LangChain cards recorded in the decisions log |
| LangChain `image_inputs` and `image_tool_message` | 12-id sample | `image_inputs` true 7, false 1 (o3-mini, which has `image_url_inputs` true), no card 4; `image_tool_message` true on all 8 ids with a card |
| `/v1` untouched | `git diff 69ad8ce HEAD --stat` filtered for `public` and `api_key` | no match; `routers/public.py` unchanged |

## Gates

- Backend `./venv/bin/python -m pytest unit_tests/ -q -m "not docker"`: 1504 passed, 13 skipped, 0 failed (baseline before the area 1446 passed, 13 skipped).
- Frontend in the worktree: `npm test` 184 passed (23 files); `npm run build` ok (`tsc -b` clean); `npm run lint` 40 problems (39 errors, 1 warning), identical to main's baseline.
- No docker-marked test applies to this area. No `.env` read or written.
