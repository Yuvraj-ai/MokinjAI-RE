# File handling build: summary for the owner

## State

- Branch `file-handling` in `.worktrees/file-handling`: 165 commits on top of `main` (`eca3c18`). `main` has not moved, so no rebase was needed. Nothing is merged or pushed.
- All nine work areas are built, each with a reviewed spec and plan and an approved code review:
  (a) sandbox hardening, (g) model Inputs, (e) B2 file store, (b) file tools, (h) agent Files switches, (f) previews, (c) instruction packs, (i) chat image upload, (d) office image.

## Verified by the orchestrator after the workflow ended (not taken from agent reports)

| Check | Result |
|---|---|
| Backend `pytest unit_tests/ -m "not docker"` on a separate scratch test DB | 2728 passed, 24 skipped, 0 failed (5 min 55 s) |
| Frontend `npm test` | 400 passed (42 files) |
| Frontend `npm run build` | OK |
| Frontend `npm run lint` | 40 problems, same as `main` |

The workflow's final check also reported: docker-marked tests 111 passed and 1 skipped for area d (one docker test is flaky and passes on rerun), one Alembic head, and the schema parity test passing.

## Needs the owner

1. **Merge approval.** When you approve: rebase `file-handling`, `deprecate-workflows` and `steering-working-style` onto `main`, re-run the checks, and fast-forward. The two small branches touch `.kiro/steering` files that also changed on `main`, so expect small conflicts.
2. **Hosted database migration.** The branch adds migrations. Your dev servers on 8001/5173 run against Neon, so Neon needs migrating (with a backup branch first) when you merge. Never done without your approval.
3. **Office image packages to review** (no Java, no Python UNO bridge): see the decision log, "Office image package review". LibreOffice in the image is 26.8.3.1 from Debian trixie.
4. **Owner actions collected during the build** (decision log, "Owner actions collected during the build"): sandbox host update and Docker flag check; a scratch B2 bucket and test keys for the live B2 tests, and applying lifecycle rules; an API key to check model Inputs and image input against real providers; one Google Drive import to check the CSP.
5. **`.env` still points storage at a Neon bucket**; switching it to Backblaze B2 is your step.

## Known open items

- Folder delete on the Files page still uses hide-only `delete_file` (logged as an orchestrator call: convert it to the version-deleting purge). Not yet done; planned as a small follow-up commit before your merge review.
- Docs review loops for some areas ended with findings carried into the build; each carried list is at the end of that area's plan and was checked by the build reviewers.
- Non-blocking review notes per area are in `.agents/tasks/file-handling/*-build-review.md`.

## Where everything is

- Owner decision log (all decisions, build-time calls, owner actions): `docs/superpowers/specs/2026-11-26-file-handling-decisions.md`
- Design: `docs/superpowers/specs/2026-11-26-file-handling-design.md`
- Per-area specs and plans: `docs/superpowers/specs/2026-11-26-file-handling-*-spec.md`, `docs/superpowers/plans/2026-11-26-file-handling-*.md`
- Reviews, gates and measured verifications: `.agents/tasks/file-handling/`
