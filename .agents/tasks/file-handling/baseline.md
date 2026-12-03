# Baseline for the file-handling build

## Base
- main tip (`git -C <main> rev-parse main`): `eca3c18b189b5e9de4f7a99a21660f0175b3f4af` ("Steering: OpenUI repair migration is applied to Neon"), same as the requested base.
- Worktree: `/home/imyuvi/projects/mokinjay project/mokinjay project/.worktrees/file-handling`, branch `file-handling` at that sha. Working tree clean.
- Other worktrees left untouched: `deprecate-workflows` (735f225), `steering-working-style` (b489d1d).

## Environment
- `backend/venv` in the worktree is a symlink to the main checkout's `backend/venv` (Python 3.14 underneath; ignored by `venv/` in .gitignore).
- `frontend/node_modules` installed in the worktree with `OPENUI_TELEMETRY_DISABLED=1 npm install` (npm blocked the `@openuidev/lang-core` postinstall telemetry script, as intended).
- The worktree has no `.env` and must not get one. Before backend tests or alembic, run in fish:
  `source '/home/imyuvi/projects/mokinjay project/mokinjay project/.agents/tasks/file-handling/test-env.fish'`
  It sets `DATABASE_URL` and `TEST_DATABASE_URL` to local `mokinjay_test`, generates throwaway `LLM_ENCRYPTION_KEY` and `JWT_SECRET_KEY`, and sets `OPENUI_TELEMETRY_DISABLED=1`. Without the two keys, 97 tests fail and 37 error (`LLM_ENCRYPTION_KEY is not set`).
- For scratch migrations, override `DATABASE_URL` to a scratch DB (for example `createdb mokinjay_fh_verify`). Local Postgres databases present: mokinjay, mokinjay_test, nexusdesk, nexusdesk_test, postgres.
- alembic needs `PYTHONPATH=.` when run from `backend/` (versions import `app`).
- Node v26.13.1, Docker 29.10.1.

## Alembic
- `env PYTHONPATH=. ./venv/bin/alembic heads` (worktree backend, local DATABASE_URL): `b5d1f7a2c9e4 (head)`. Single head, matching the brief.

## Frontend lint (main checkout, read-only run of `npm run lint`)
- 40 problems (39 errors, 1 warning) in 28 files.
- By rule: 20 `@typescript-eslint/no-unused-vars`, 9 `@typescript-eslint/no-explicit-any`, 5 `react-refresh/only-export-components`, 3 `react-hooks/refs`, 2 `react-hooks/set-state-in-effect`, 1 `react-hooks/exhaustive-deps`.
- The worktree at the base shows the same 40 (39 errors, 1 warning).

## Backend tests (worktree, `cd backend && ./venv/bin/python -m pytest unit_tests/ -q -m "not docker"`, with test-env.fish sourced)
- 1390 passed, 13 skipped, 22 deselected, 3 warnings, 0 failed (209 s).
- Standing failures: none. The `test_builtin_tools.py` `@tool` decorator failures the steering mentions do not occur on this base.
