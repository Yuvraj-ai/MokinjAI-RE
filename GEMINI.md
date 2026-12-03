# Mokinjay Project — Gemini Context & Project Memory

## Core Identity & Goal
- **Product:** Mokinjay is an **AI agent platform as a service**.
- **Mission:** Users construct custom AI agents from a per-workspace resource library (prompts, structured outputs, LLM profiles, tools, skills, connectors, files, data sources), and expose each agent as an API endpoint with an API key.
- **External Integration:** External applications call `/v1/chat` or `/v1/agent` with Bearer API keys (`mk_...`) to integrate AI capabilities without maintaining their own AI stack.
- **Legacy Warning:** The visual workflow canvas (`/workflows`) is deprecated. The agent builder is the active product surface.

---

## Architecture & Tech Stack

| Component | Technology / Framework |
|---|---|
| **Backend** | Python 3.12+, FastAPI (port 8001), SQLAlchemy 2 (asyncpg), Pydantic v2, Alembic |
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS 3, Zustand, TanStack Query, React Router 7, CodeMirror 6 |
| **Database** | PostgreSQL only (JSONB, timezone-aware timestamps). SQLite is completely retired. |
| **AI / LLM** | LangChain 1.x, LangGraph, MultiServerMCPClient (`langchain-mcp-adapters`), provider SDKs (OpenAI, Anthropic, Google GenAI) |
| **Sandbox** | Docker container per agent run (`--network none`, read-only root, non-root user 1000:1000, tmpfs work/output, 256MB RAM limit) with Subprocess local fallback and remote InstaBox daemon |
| **Storage** | Pluggable `FilesystemStorage` (local default) or `S3Storage` (Backblaze B2 / S3) |
| **Security** | Fernet encryption (`LLM_ENCRYPTION_KEY`) for credentials at rest; SHA-256 for public API keys; server-side `sessions` table |

---

## Strict Development Rules & Conventions

1. **Test-Driven Development (TDD):**
   - Every backend feature or bug fix must have a unit test written first (`backend/unit_tests/`).
   - Run tests using `backend/venv/bin/python -m pytest unit_tests/ -q -m "not docker"`.
   - Local test DB must be named ending in `_test` (default `mokinjay_test`).
2. **Virtual Environment:**
   - Always run Python commands through `backend/venv/bin/python`. Never use system Python.
   - Pinned dependencies live in `backend/requirements.txt`.
3. **No Deletions During Refactoring:**
   - Mark unused code for future cleanup instead of deleting lines during simplification.
4. **Database & Migrations:**
   - Both app and Alembic read the repo-root `.env` by absolute path.
   - Migrations against remote/hosted DBs require `ALLOW_REMOTE_MIGRATIONS=1`.
   - Never run migrations against hosted databases without explicit user permission. Test schema changes on a scratch database first.
5. **Backend Authoritative:**
   - Backend validation is authoritative; frontend validation is for user convenience.
   - Conflicts return HTTP 409 (not 400).
6. **Port & Fallback Routes:**
   - Backend runs on port 8001 (not 8000).
   - Silent stub `@app.get("/v1/models")` returns empty JSON list to prevent local AI tools from polluting logs.

---

## Key Commands

```bash
# Backend tests
cd backend && ./venv/bin/python -m pytest unit_tests/ -q -m "not docker"

# Start Backend (Port 8001)
cd backend && ./venv/bin/uvicorn app.main:app --reload --port 8001

# Migrations
cd backend && ./venv/bin/alembic upgrade head

# Seed admin user & default workspace (idempotent)
backend/venv/bin/python backend/seed.py --email admin@example.com --generate-password

# Frontend dev / build
cd frontend && npm run dev
cd frontend && npm run build
```
