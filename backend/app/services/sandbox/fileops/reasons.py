"""Closed sets of "not delivered" reasons and the status text shown to the model."""

from .limits import NAME_MAX, PIXEL_CAP

KERNEL_REASONS = frozenset(
    {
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
)
HOST_REASONS = frozenset(
    {"storage_error", "container_lost", "invalid_file", "type_not_allowed"}
)

_MIB = 2**20


def hint(reason: str, *, max_files: int, max_bytes: int) -> str:
    mib = max_bytes // _MIB
    table = {
        "invalid_format": "the file is not valid for its extension; recreate it with the right library",
        "zip_limits": "the Office archive has too many entries or expands too much",
        "bad_name": f"use a plain file name (at most {NAME_MAX} characters, no folders) directly in /app/output",
        "not_utf8": "text files must be valid UTF-8",
        "pixel_cap": f"the image has more than {PIXEL_CAP:,} pixels; make it smaller",
        "output_cap_files": f"at most {max_files} files are delivered per run; remove or merge files",
        "output_cap_bytes": f"at most {mib} MiB are delivered per run; remove or shrink files",
        "encrypted": "encrypted files cannot be delivered; save an unencrypted copy",
        "macro_file": "macro-enabled files cannot be delivered; save without macros",
        "storage_error": "the file store failed; it may work if the request is repeated",
        "container_lost": "the sandbox was lost before the file could be collected",
        "invalid_file": "the file was rejected by the file store as invalid",
        "type_not_allowed": "this file type cannot be delivered",
    }
    return table.get(reason, "the file could not be delivered")


def render_status(
    delivered: list[dict],
    not_delivered: list[dict],
    *,
    max_files: int = 50,
    max_bytes: int = 209_715_200,
) -> str:
    if not delivered and not not_delivered:
        return "No files in /app/output."
    lines: list[str] = []
    if delivered:
        lines.append("Delivered:")
        for item in delivered:
            lines.append(f"- {item['name']} ({item.get('size', 0)} bytes)")
    if not_delivered:
        lines.append("Not delivered:")
        for item in not_delivered:
            reason = item["reason"]
            text = hint(reason, max_files=max_files, max_bytes=max_bytes)
            lines.append(f"- {item['name']}: {reason}. {text}")
    return "\n".join(lines)
