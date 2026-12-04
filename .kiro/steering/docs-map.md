---
inclusion: auto
name: docs-map
description: Map of the local-only docs/ tree (plans, specs, ADRs, manuals, runbooks) and how to use it. Use when you need deeper design detail than the steering files hold.
---

# Docs map

`docs/` is gitignored and local-only. It may be absent on a fresh clone. Treat it as read-only reference, and never quote commit identifiers or dates from it into tracked files.

| Path | Contents |
|---|---|
| [KIRO-ONESHOT.md](../../KIRO-ONESHOT.md) | Consolidated implementation summary. |
| `docs/reference/decisions.md` | Detailed public API and OpenUI decisions, with a link to architecture steering. |
| `docs/reference/project-status.md` | Feature table, completed work, known gaps. |
| `docs/superpowers/ROADMAP.md` | Build tracker: built / tested / verified per feature. |
| `docs/superpowers/specs/` | Design specs per feature. |
| `docs/superpowers/plans/` | Implementation plans per feature. |
| `docs/guides/backend-manual/` | 18-chapter backend manual (stack, config, models, auth, routers, sandbox, engine, migrations, recipes, verification, watch-outs). |
| `docs/guides/frontend-manual/` | Frontend manual (stack, Vite proxy, styling, API layer, stores, hooks, pages, canvas, UI flows). |
| `docs/guides/agent-workflow-manual.md` | Safe operating procedure for agents in this repo. |
| `docs/guides/deployment-architecture.md`, `deploy-render.md`, `admin-otp-setup.md` | Hosting decisions, Render runbook, OTP setup. |

## Tracked deployment files

`render.yaml` defines the Render services. [The InstaBox daemon runbook](../../backend/deploy/README-sandbox-daemon.md) covers the remote sandbox, and `docker/` contains the image builds. See [public demo setup](../../README.md#public-demo) for the local and Render activation steps.

## Guidance

- Prefer the code when it disagrees with a doc, then flag the drift.
- The ROADMAP header reports the latest suite state; rerun the suite rather than trusting it.
