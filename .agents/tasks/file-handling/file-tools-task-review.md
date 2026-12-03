# Review: file tools tasks 17 and 18 (dd163a0..HEAD)

PF.current lists both "17: Builder-verifies, measured and recorded" and "18: Steering, whole-area verification, leftovers". Both were reviewed. Task 18 is the last entry of PF.tasks.

Task 17 adds 11 docker tests (the plan lists 10 plus the old-image check). It also fixes a memory bug the measurement exposed: a ~90 MiB DOCX raised VmHWM by 197 MiB, over the 128 MiB bound in R11. Task 18 updates steering only and records whole-area results in the commit message. Watch for: nothing blocking.

**Verdict**: APPROVED

## High-level view

The zip fix replaces whole-file reads with a read-only memory map in output validation and in the delivered-MIME sniff. A small seekable wrapper is needed because `mmap` has no `seekable()` on the image's Python 3.12. Classification is unchanged: a PK file still goes through `_office_family`, then "zip" if not OOXML, and only a non-PK file takes the `kind_of` path. Red tests were recorded first. They spy on the input type given to `_office_family` and forbid `readers._sniff`, so they fail on the old code.

The steering edits follow the task text: persist mode, `SANDBOX_OUTPUT_TMPFS_MARGIN_MB` default 16, the handshake, the "advisory against hostile code" ledger note, closed reason sets, and the structure entries. They hold no dates, hashes or secrets. The decision log has the twelve calls, the measurements, the run-end table and the owner action. `docs/` stays untracked. The diff touches no `/v1` or API-key file and no Alembic file, and deletes nothing.

<details>
<summary>Issues (2)</summary>

1. **Dead `global last_note` in `validate._check`** (confirmed, nit): `_check` no longer assigns `last_note`. Remove the declaration when next touched.
2. **mmap and concurrent truncation** (possible, informational): a mapped file shrunk during validation could raise SIGBUS. Validation runs after the job returns and the ledger is documented as advisory, so the risk is accepted.

</details>

<details>
<summary>Details</summary>

### Memory-mapped zip validation
`_check` reads a 64 KiB head, keeps the non-zip path unchanged, and maps zips. `zip_entry_count` uses `rfind`, `unpack_from` and slicing, all supported by mmap. `zip_precheck` and `is_macro_enabled` go through `zip_file`, so `zipfile` gets a seekable object. `is_encrypted` still gets only the head. `finish._mime` uses `kinds.file_family`. An empty file cannot start with PK, so mmap never gets a zero length. The decision log records +197 MiB becoming +18.4 MiB.

### Docker tests and records
All planned tests exist. The log records that cap tests were seen failing with oversized scratch caps and that the scratch image tag was removed. The run-end table matches Task 16b. Whole-area results from the commit message: 2150 unit tests passed, 74 docker passed with 1 known pre-existing failure, the public.py, api_keys and public_limits diff empty, hygiene and schema parity passing.

</details>

<details>
<summary>File map</summary>

- `fileops/validators.py`: `_MappedFile`, `zip_file`, used by the zip checks
- `fileops/kinds.py`: `file_family` (mmap sniff), `_office_family` accepts a map
- `fileops/validate.py`: `_check` split into `_check` and `_check_content`, mapping zips
- `fileops/finish.py`: MIME via `kinds.file_family`
- `unit_tests/test_file_tools_docker.py`: 11 docker checks
- `test_fileops_finish.py`, `test_fileops_validate.py`: red-first tests for the mapping
- `test_sandbox_queue.py`: fake accepts `persist_output`
- `.kiro/steering/*`: state-only updates

</details>
