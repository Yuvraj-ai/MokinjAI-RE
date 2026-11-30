from app.services.sandbox.fileops import limits
from app.services.sandbox.fileops.reasons import (
    HOST_REASONS,
    KERNEL_REASONS,
    hint,
    render_status,
)


def test_kernel_reasons_are_the_closed_set():
    assert KERNEL_REASONS == {
        "invalid_format",
        "zip_limits",
        "bad_name",
        "not_utf8",
        "pixel_cap",
        "output_cap_files",
        "output_cap_bytes",
        "encrypted",
        "macro_file",
    }
    assert HOST_REASONS == {
        "storage_error",
        "container_lost",
        "invalid_file",
        "type_not_allowed",
    }
    assert KERNEL_REASONS.isdisjoint(HOST_REASONS)


def test_every_reason_has_a_hint():
    for reason in KERNEL_REASONS | HOST_REASONS:
        assert hint(reason, max_files=50, max_bytes=209715200)
    assert "50" in hint("output_cap_files", max_files=50, max_bytes=209715200)
    assert "200 MiB" in hint("output_cap_bytes", max_files=50, max_bytes=209715200)
    assert "40,000,000" in hint("pixel_cap", max_files=50, max_bytes=209715200)
    assert "120" in hint("bad_name", max_files=50, max_bytes=209715200)


def test_render_status_lists_both_lists():
    text = render_status(
        [{"name": "a.md", "size": 1200, "sha256": None, "mime_type": "text/markdown"}],
        [{"name": "x.xlsx", "reason": "invalid_format"}],
    )
    for part in ("Delivered", "a.md", "Not delivered", "x.xlsx", "invalid_format"):
        assert part in text
    assert hint("invalid_format", max_files=50, max_bytes=209715200) in text
    assert render_status([], []) == "No files in /app/output."
    only = render_status(
        [{"name": "a.md", "size": 1, "sha256": None, "mime_type": "text/markdown"}], []
    )
    assert "Not delivered" not in only


def test_limits_match_the_spec():
    assert limits.LEDGER_HASH_MAX_BYTES == 64 * 2**20
    assert limits.PIXEL_CAP == 40_000_000
    assert limits.PAGE_IMAGES_MAX_PER_CALL == 4
    assert limits.IMAGES_TOTAL_MAX_BYTES == 12 * 2**20
    assert limits.WRITE_CONTENT_MAX_BYTES == 4 * 2**20
    assert limits.FOOTER_PREFIX == "[fileops:"
