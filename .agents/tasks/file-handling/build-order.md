# File handling: build order

Sources: brief.md, design `docs/superpowers/specs/2026-11-26-file-handling-design.md` (called "the design"), decision log `...-decisions.md`. Base: main at `eca3c18b189b5e9de4f7a99a21660f0175b3f4af`. Alembic head checked with `PYTHONPATH=. ./venv/bin/alembic heads`: single head `b5d1f7a2c9e4` (model-catalog already merged). Each new revision's `down_revision` is the head found at build time.

## Fixed order, slugs, design headings, revisions

| # | Area | Slug | Design heading (exact) | Alembic revision |
|---|---|---|---|---|
| 1 | a | sandbox-hardening | `### Area (a): sandbox hardening flags and tests` | none |
| 2 | g | model-inputs | `### Area (g): model capability Inputs (Text, Image) on the Models page` | **R1** `llm_profiles.input_modalities` JSONB NOT NULL, server_default `'["text"]'::jsonb`, plus the data step flagging hosted rows `inputs_unconfirmed`. Parent: head at build time (now `b5d1f7a2c9e4`). |
| 3 | e | file-store | `### Area (e): generated-file and chat-upload store on B2, endpoints, Save to library` | **R2** new tables `chat_files` and `storage_purges` (columns, indexes and server defaults per design §5.1). Parent: R1. |
| 4 | b | file-tools | `### Area (b): run ledger, mandatory tools, fileops, persistent output, manifest and validation` | none |
| 5 | h | agent-files | `### Area (h): agent config Files section with three switches` | **R3** `agents.files` JSONB nullable. Parent: R2. |
| 6 | f | previews | `### Area (f): previews in the frontend` | none |
| 7 | c | instruction-packs | `### Area (c): per-format instruction packs for model-written Python` | none |
| 8 | i | chat-image-upload | `### Area (i): chat image upload path` | none |
| 9 | d | office-image | `### Area (d): office sandbox image, confinement launcher, recalc/render/convert tools` | none |

Exactly three revisions (design §5.1), chained linearly R1 -> R2 -> R3 in build order g, e, h. Each revision lands in the same commit as its model attributes so `test_schema_parity.py` passes; verify on a scratch local DB (`mokinjay_fh_verify`) and `mokinjay_test`, never on Neon. Re-run `alembic heads` at the start of areas g, e and h; if another head appeared, rebase and re-parent.

## Why each area sits where it does

1. **a sandbox-hardening.** No dependencies. Every later container change (persist mode, office tmpfs, `exec_as`) builds on the flag set in `DockerBackend._run_command` and the host-side output caps (layer 2). Easiest and unblocks b and d.
2. **g model-inputs.** Unblocked (model-catalog merged). Self-contained backend plus Models page. It supplies `input_modalities` that b (image tool results), h, i and d read, and it is the first migration, so it takes the head.
3. **e file-store.** Needs no other area to build the store, sweeper, endpoints, library-delete purge and Save to library. b (delivered files), f, h and i consume it. It takes R2 right after g so the chain stays linear in merge order.
4. **b file-tools.** Needs a (flags, caps, persist-mode tmpfs) and e (`chat_files`, `persist_generated_files`) and g (capability for image tool results). It is the largest change and the base for c and d.
5. **h agent-files.** Needs g (capability) and b (attach rules). It adds R3 and the config-dialog switches, and wires the switch checks into the seams left by e and b (see gaps).
6. **f previews.** Needs e (endpoints). Frontend only, so it sits after the backend areas it reads and before i, which reuses its dialog and chips.
7. **c instruction-packs.** Needs b (attached with `execute_python`, `_system_prompt` block). Small; kept after f so the larger frontend dependency of i is ready.
8. **i chat-image-upload.** Needs e, g, h and f (thumbnails, preview). Pillow worker, history handling, staging of chat files, composer UI.
9. **d office-image.** Needs a, b, c and i (image capability for `office_render`). It carries the LibreOffice stop rule (Java or any package outside the expected set, including `fonts-dejavu`, reportlab and new packages) so it is last: a stopped area d blocks nothing else.

Design dependency check: b needs a (ok), c needs b (ok), d needs a, b, c, i (ok), f needs e (ok), h needs g and b (ok), i needs g, h, e, f (ok), e needs nothing (ok), g needs model-catalog (merged). The fixed order places every hard prerequisite first except the items below.

## Dependencies the fixed order violates, and which spec covers the gap

1. **b needs c (design area b, "Dependencies": the `file_format_guide` tool; its system-prompt block and `execute_python` description tell the model to call it).** b precedes c. *b's spec* must not mention `file_format_guide` in the prompt block or tool description. *c's spec* adds the tool, attaches it with `execute_python` and adds the prompt sentence.
2. **b needs the three switches (Document output gates write tools, persist mode and output pipeline; Document upload or library files gate the read tools) but `agents.files` arrives in h.** *b's spec* defines a `FileSwitches` value (document_upload, document_output, media_upload) and one resolver `resolve_file_switches(agent)` that reads `agent.files` if present and returns all-off for NULL or a missing attribute. Tests inject switches directly. *h's spec* adds the column, `AgentFiles` validation and makes the resolver read it, and adds an end-to-end Playground test. Until h merges, Playground agents see no new tools, which is the safe reading.
3. **b needs i (design area b, "Dependencies": image-capability check for `read_file` images; `image_tool_message` is read nowhere today).** *b's spec* includes a small helper `model_accepts_tool_images(input_modalities, profile)` that reads `image_tool_message` from the LangChain profile, and the text-only fallback. *i's spec* keeps the per-provider content-block translation and token-measurement checks (builder-verifies item 7) and re-confirms the helper per provider.
4. **e needs h (area e: the chat upload route checks the agent's switches) and i (images).** *e's spec* builds the upload route for documents with session/agent resolution, the `api_key_id` 404, size gate, sniff and storage, and leaves one seam `check_upload_allowed(agent, model, category)` that allows by default. *h's spec* fills the seam for the switches and the `media_type_not_supported` / `media_upload_off` answers. *i's spec* adds the image branch (worker processing, model copy, 10 MB gate).
5. **e needs b (strict rules "live in `fileops`": zip pre-check, `is_encrypted`, `is_macro_enabled`).** *e's spec* creates the stdlib-only pure validators in `backend/app/services/sandbox/fileops/` (zip pre-check, encrypted and macro detection, strict UTF-8 and JSON) and `file_sniff.strict_validate` using them. *b's spec* builds on that module (ledger, resolver, readers, manifest) and must reuse it, not duplicate it.
6. **e uses a limited worker subprocess for the table preview ("the `image_worker`-style launcher"), but the image worker is i.** *e's spec* builds a generic resource-limited worker launcher (RLIMIT_CPU, RLIMIT_AS, wall-clock kill) used by `file_previews`. *i's spec* reuses it for `image_worker`.
7. **f needs i (design area f: attachments in messages; thumbnails on user messages).** *f's spec* owns the backend `ChatMessageResponse.attachments` field and the `get_session` query (generated files on assistant messages already exist after b and e), the preview dialog, chips, `api/chatFiles.ts`, and the `files_delivered` / `files_not_delivered` activity cards. *i's spec* adds the composer (attach, paste, drop, per-image remove, thumbnails strip) and user-message attachments using f's components.
8. **e's `persist_generated_files` is called by b.** *e's spec* builds and tests the function (storage write, rows, events payload) with fakes; *b's spec* wires it into the `finally` block of `stream_turn` and the session. No violation, recorded so the split is explicit.

## Rules carried into every area

- `/v1` stays untouched; the §5.2 regression test is written in b (first area to add `file_features`) and extended by h and i.
- `stream_turn` gains `file_features: bool = False` in b; `attachment_ids` is added in i.
- Each area: spec, plan, independent review of both, build with TDD, fresh review of the diff, fix findings, tests green, then the next area.
- Area d: run the `apt-get install -s` closure check first; on Java or an unexpected package, send a warning to the parent and continue (nothing after d).
