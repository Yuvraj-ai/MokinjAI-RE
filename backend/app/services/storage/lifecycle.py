"""B2 lifecycle backstop for the expiring prefixes (spec R18).

The sweeper is the primary expiry path; these bucket rules catch anything it missed.
Library files under `workspaces/` never get a rule. Applying to a bucket is a hosted
change, so the CLI defaults to `--show`.

    python -m app.services.storage.lifecycle [--show | --apply]
"""

import argparse
import json
import sys
from collections.abc import Sequence

from botocore.exceptions import ClientError

from app.config import get_settings
from app.services.storage import S3Storage, get_storage, s3_settings

EXPIRING_PREFIXES = ("generated/", "chat-uploads/")


def lifecycle_storage() -> S3Storage:
    """`S3Storage` for the lifecycle calls: the runtime settings, with the separate
    lifecycle key pair when both halves are set."""
    kwargs = s3_settings()
    if kwargs is None:
        raise RuntimeError("Object storage is not configured")
    settings = get_settings()
    key_id = settings.STORAGE_S3_LIFECYCLE_ACCESS_KEY_ID
    secret = settings.STORAGE_S3_LIFECYCLE_SECRET_ACCESS_KEY
    if key_id and secret:
        kwargs = {**kwargs, "access_key_id": key_id, "secret_access_key": secret}
    return S3Storage(**kwargs)


def _slug(prefix: str) -> str:
    return prefix.strip("/").replace("/", "-")


def build_lifecycle_configuration(days: int, noncurrent_days: int = 1) -> dict:
    """Three plain rules per expiring prefix: expire, clean delete markers, drop old versions."""
    rules: list[dict] = []
    for prefix in EXPIRING_PREFIXES:
        name = _slug(prefix)
        rules.append(
            {
                "ID": f"{name}-expire",
                "Status": "Enabled",
                "Filter": {"Prefix": prefix},
                "Expiration": {"Days": days},
            }
        )
        rules.append(
            {
                "ID": f"{name}-delete-markers",
                "Status": "Enabled",
                "Filter": {"Prefix": prefix},
                "Expiration": {"ExpiredObjectDeleteMarker": True},
            }
        )
        rules.append(
            {
                "ID": f"{name}-noncurrent",
                "Status": "Enabled",
                "Filter": {"Prefix": prefix},
                "NoncurrentVersionExpiration": {"NoncurrentDays": noncurrent_days},
            }
        )
    return {"Rules": rules}


def show(storage: S3Storage, days: int) -> dict:
    """The desired and the current configuration. Never writes."""
    try:
        response = storage.client.get_bucket_lifecycle_configuration(Bucket=storage.bucket)
        current = {"Rules": response.get("Rules", [])}
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "NoSuchLifecycleConfiguration":
            raise
        current = {"Rules": []}
    return {"desired": build_lifecycle_configuration(days), "current": current}


def apply(storage: S3Storage, days: int) -> None:
    storage.client.put_bucket_lifecycle_configuration(
        Bucket=storage.bucket,
        LifecycleConfiguration=build_lifecycle_configuration(days),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.services.storage.lifecycle")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--show", action="store_true", help="print desired and current rules (default)")
    mode.add_argument("--apply", action="store_true", help="put the desired rules on the bucket")
    args = parser.parse_args(argv)

    if not isinstance(get_storage(), S3Storage):
        print("Lifecycle rules need the S3 backend; object storage is not configured.", file=sys.stderr)
        return 2
    storage = lifecycle_storage()
    days = get_settings().FILES_EXPIRY_DAYS
    if args.apply:
        apply(storage, days)
        print(f"Applied lifecycle rules to bucket {storage.bucket} ({days} days).")
    else:
        print(json.dumps(show(storage, days), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
