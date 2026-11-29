# Working with the owner

Durable preferences the owner has stated. Extend this file when the owner states a new one. Describe state only: no dates, commit hashes or secrets.

## Grounding

- Read the `.kiro` steering files and, when present, the local `docs/` tree before acting. Do not act on what merely seems the right method.
- Load the matching skills before the work (brainstorming before design, writing-plans before multi-step builds, test-driven-development for code, systematic-debugging for bugs, verification-before-completion before claiming done, requesting-code-review when finishing). Use the available search and documentation tools for research.
- For a non-trivial design problem, survey how named industry systems handle it (with sources) before choosing an approach, and map the choice to that practice. Include open-source agents read from their real source when relevant. Delete any clones afterwards and never copy GPL code.

## Decisions and scope

- The owner decides scope and timing. Describe each piece with its cost and value; never label work as v1/v2 or now/later, and never decide what ships when.
- Present open decisions one at a time, each with its description, options, evidence and a recommendation, then wait for the answer.
- Back every recommendation and every pushback with real research, cited.
- When an answer is ambiguous, ask which meaning was intended before recording it.
- Record decisions in a local decision log under `docs/superpowers/specs/` as they are made; deferred items go there with the research already done.
- The public `/v1` API and API keys are out of scope until the owner reopens them.
- If a new system dependency appears (for example Java pulled in by LibreOffice), stop and ask.

## Stack facts the owner has fixed

- File storage is Backblaze B2 through its S3-compatible API. Do not compare or propose other storage backends. Changing `.env` is the owner's step.
- Website deployments use Render. The Docker sandbox cannot run on Render and needs its own host.
- The owner can supply an LLM API key or temporary container access for testing on request. Keys never go into tracked files.

## Isolation and merging

- Other work runs concurrently in this repository, including other worktrees. Do feature work through a workflow in a new worktree off the current `main`. Do not edit the main checkout for feature work.
- Never merge into `main` without the owner's explicit approval. Before asking, re-run build, tests and lint yourself (a reviewer may not have), confirm `main` has not moved, and check the branch does not clash with other open worktrees (files and the Alembic head).
- Do not push unless asked. Do not touch the owner's running dev servers or the hosted database.

## Other agents

The owner's environment offers Antigravity CLI and Codex. Use them where their capabilities help, for example an independent review.

## Workflow mechanics

- Pass `report_path` inside the `inputs` of `run_workflow`, not as a separate argument. Check the step received it.
- Check on running workflows periodically; a step can stall without notice.
- Fish shell: avoid chained parenthesised command substitutions; run commands separately.
