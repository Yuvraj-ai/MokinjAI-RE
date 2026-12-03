# Source in fish before running backend tests or alembic in the worktree:
#   source '/home/imyuvi/projects/mokinjay project/mokinjay project/.agents/tasks/file-handling/test-env.fish'
# The worktree has no .env (and must never get one), so settings come from the
# environment. Points only at LOCAL Postgres; keys are throwaway, generated per shell.
set -l WT '/home/imyuvi/projects/mokinjay project/mokinjay project/.worktrees/file-handling'
set -gx DATABASE_URL postgresql+asyncpg://imyuvi@localhost:5432/mokinjay_test
set -gx TEST_DATABASE_URL postgresql+asyncpg://imyuvi@localhost:5432/mokinjay_test
set -gx LLM_ENCRYPTION_KEY ($WT/backend/venv/bin/python $WT/scripts/generate_fernet_key.py | string match -r '^LLM_ENCRYPTION_KEY=.*' | string replace 'LLM_ENCRYPTION_KEY=' '')
set -gx JWT_SECRET_KEY ($WT/backend/venv/bin/python $WT/scripts/generate_jwt_secret.py | string match -r '^JWT_SECRET_KEY=.*' | string replace 'JWT_SECRET_KEY=' '')
set -gx OPENUI_TELEMETRY_DISABLED 1
