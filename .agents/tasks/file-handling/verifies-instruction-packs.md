# Builder-verifies: instruction packs (area c)

Start commit: see `instruction-packs-start.txt`.

| Item | How | Result |
|---|---|---|
| Baseline | `test_file_tools_agent.py test_file_tools_v1_regression.py test_agent_files_runtime.py -m "not docker"` | 59 passed |
| Licence of Anthropic skills text (§9 item 10) | Fetched `skills/{docx,pdf,pptx,xlsx}/LICENSE.txt` from raw.githubusercontent.com/anthropics/skills/main; root `LICENSE` 404 | All four are Apache License 2.0; packs written in original wording regardless |
| python-docx comments API | docker `test_docx_has_comments_api_and_no_tracked_change_api` | `add_comment(runs, text, author, initials)` present; no tracked-change or revision API; design's "no comments API" is stale |
| Pitfalls against pinned libraries | `RUNDOCKER unit_tests/test_file_guides_docker.py` | 17 passed (formula no cached value, data_only save replaces formulas, text cells, load_workbook params, merged anchor, docx run flattening and headers, pptx no duplicate, run flattening, SVG rejected, EMF accepted as image/x-wmf, hex colour, reportlab escaping, scanned PDF empty text) |
| DejaVu path and glyphs | docker `test_reportlab_dejavu_renders_cyrillic_and_lacks_cjk` | `/usr/share/fonts/truetype/dejavu/DejaVuSans(.ttf|-Bold.ttf)` exist; Cyrillic round-trips through pypdf; U+4E2D not in `charToGlyph` (attribute name in reportlab 5.1.2 is `charToGlyph`) |
| reportlab minimum | docker + unit test | 5.1.2 >= 5.1.0 |
| Pack size / token cost | `test_rendered_guides_have_no_braces_and_fit_the_budget` | base/office chars: xlsx 2351/2412, docx 1833/1822, pptx 1848/1847, pdf 1928/1928 (cap 9000) |
| Full gate | `pytest unit_tests/ -q -m "not docker"` | 2307 passed, 21 skipped, 0 failed; no standing test_builtin_tools failures appeared |
| Schema/hygiene | `test_schema_parity.py test_repo_hygiene.py` | 4 passed |
| Scope | `git diff --name-only <start> HEAD` | only pack files, agent_tools/agent_runtime, tests, two steering files; no public.py, api_keys, public_limits, alembic, frontend |
