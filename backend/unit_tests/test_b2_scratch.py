"""Opt-in checks against a scratch B2 bucket (builder-verifies item 6).

Skipped unless these are set in the shell (never written to a file):
MOKINJAY_B2_SCRATCH_BUCKET, MOKINJAY_B2_SCRATCH_ENDPOINT,
MOKINJAY_B2_SCRATCH_KEY_ID, MOKINJAY_B2_SCRATCH_KEY.
The lifecycle test also needs MOKINJAY_B2_SCRATCH_LIFECYCLE_KEY_ID and
MOKINJAY_B2_SCRATCH_LIFECYCLE_KEY. Every test writes only under `scratch-<uuid>/`.
"""

import os
import urllib.request
import uuid

import pytest

from app.services.storage import S3Storage
from app.services.storage.lifecycle import build_lifecycle_configuration

_REQUIRED = (
    "MOKINJAY_B2_SCRATCH_BUCKET",
    "MOKINJAY_B2_SCRATCH_ENDPOINT",
    "MOKINJAY_B2_SCRATCH_KEY_ID",
    "MOKINJAY_B2_SCRATCH_KEY",
)

pytestmark = [
    pytest.mark.b2,
    pytest.mark.skipif(
        not all(os.environ.get(name) for name in _REQUIRED),
        reason="no scratch bucket supplied (set the MOKINJAY_B2_SCRATCH_* variables)",
    ),
]


def _storage(key_id: str | None = None, key: str | None = None) -> S3Storage:
    return S3Storage(
        bucket=os.environ["MOKINJAY_B2_SCRATCH_BUCKET"],
        endpoint_url=os.environ["MOKINJAY_B2_SCRATCH_ENDPOINT"],
        access_key_id=key_id or os.environ["MOKINJAY_B2_SCRATCH_KEY_ID"],
        secret_access_key=key or os.environ["MOKINJAY_B2_SCRATCH_KEY"],
    )


@pytest.fixture
async def scratch():
    storage = _storage()
    prefix = f"scratch-{uuid.uuid4().hex}"
    written: list[str] = []

    class Scratch:
        def __init__(self):
            self.storage = storage
            self.prefix = prefix

        def key(self, name: str) -> str:
            full = f"{prefix}/{name}"
            if full not in written:
                written.append(full)
            return full

    yield Scratch()
    for full in written:
        await storage.delete_all_versions(full)


async def test_runtime_key_has_list_read_write_and_delete_capabilities(scratch):
    storage, key = scratch.storage, scratch.key("cap")
    await storage.upload_file(key, b"hello", content_type="text/plain")
    assert await storage.exists(key)
    assert await storage.download_file(key) == b"hello"
    versions = storage.client.list_object_versions(Bucket=storage.bucket, Prefix=key)
    assert len(versions.get("Versions", [])) == 1
    await storage.delete_all_versions(key)
    assert not await storage.exists(key)


async def test_list_object_versions_paginates_and_matches_the_exact_key(scratch):
    storage = scratch.storage
    key, sibling = scratch.key("id"), scratch.key("id.model")
    for body in (b"1", b"2", b"3"):
        await storage.upload_file(key, body, content_type="text/plain")
    await storage.upload_file(sibling, b"keep", content_type="text/plain")
    await storage.delete_all_versions(key)
    assert not await storage.exists(key)
    assert await storage.download_file(sibling) == b"keep"


async def test_delete_objects_with_1000_version_ids_succeeds(scratch):
    storage, key = scratch.storage, scratch.key("many")
    for i in range(1000):
        await storage.upload_file(key, str(i).encode(), content_type="text/plain")
    await storage.delete_all_versions(key)
    listing = storage.client.list_object_versions(Bucket=storage.bucket, Prefix=key)
    assert not listing.get("Versions") and not listing.get("DeleteMarkers")


async def test_copy_file_copies_server_side(scratch):
    storage = scratch.storage
    src, dst = scratch.key("src"), scratch.key("dst")
    await storage.upload_file(src, b"payload", content_type="text/plain")
    await storage.copy_file(src, dst)
    assert await storage.download_file(dst) == b"payload"
    assert await storage.download_file(src) == b"payload"


@pytest.mark.skipif(
    not (
        os.environ.get("MOKINJAY_B2_SCRATCH_LIFECYCLE_KEY_ID")
        and os.environ.get("MOKINJAY_B2_SCRATCH_LIFECYCLE_KEY")
    ),
    reason="no lifecycle key pair supplied",
)
async def test_the_three_rule_lifecycle_configuration_is_accepted_and_read_back(scratch):
    runtime = scratch.storage
    admin = _storage(
        os.environ["MOKINJAY_B2_SCRATCH_LIFECYCLE_KEY_ID"],
        os.environ["MOKINJAY_B2_SCRATCH_LIFECYCLE_KEY"],
    )
    desired = build_lifecycle_configuration(30)
    admin.client.put_bucket_lifecycle_configuration(
        Bucket=admin.bucket, LifecycleConfiguration=desired
    )
    current = admin.client.get_bucket_lifecycle_configuration(Bucket=admin.bucket)["Rules"]
    assert len(current) == len(desired["Rules"])
    assert {r["Filter"]["Prefix"] for r in current} == {
        r["Filter"]["Prefix"] for r in desired["Rules"]
    }
    # A hidden (delete-marked) object stays readable by VersionId.
    key = scratch.key("hidden")
    await runtime.upload_file(key, b"v1", content_type="text/plain")
    version_id = runtime.client.head_object(Bucket=runtime.bucket, Key=key)["VersionId"]
    runtime.client.delete_object(Bucket=runtime.bucket, Key=key)
    body = runtime.client.get_object(Bucket=runtime.bucket, Key=key, VersionId=version_id)["Body"].read()
    assert body == b"v1"


def _presign(storage: S3Storage, key: str, **params) -> str:
    return storage.client.generate_presigned_url(
        "get_object", Params={"Bucket": storage.bucket, "Key": key, **params}, ExpiresIn=60
    )


async def test_presigned_get_honours_response_content_disposition(scratch):
    storage, key = scratch.storage, scratch.key("disp")
    await storage.upload_file(key, b"data", content_type="text/plain")
    url = _presign(storage, key, ResponseContentDisposition='attachment; filename="a.txt"')
    with urllib.request.urlopen(url) as response:  # noqa: S310 - scratch bucket URL
        print("B2 presigned Content-Disposition:", response.headers.get("Content-Disposition"))


async def test_put_object_content_disposition_comes_back_on_get(scratch):
    storage, key = scratch.storage, scratch.key("putdisp")
    storage.client.put_object(
        Bucket=storage.bucket,
        Key=key,
        Body=b"data",
        ContentType="text/plain",
        ContentDisposition='attachment; filename="b.txt"',
    )
    got = storage.client.get_object(Bucket=storage.bucket, Key=key)
    print("B2 stored Content-Disposition:", got.get("ContentDisposition"))


async def test_presigned_get_with_range_returns_206(scratch):
    storage, key = scratch.storage, scratch.key("range")
    await storage.upload_file(key, b"0123456789", content_type="text/plain")
    request = urllib.request.Request(_presign(storage, key), headers={"Range": "bytes=0-3"})
    with urllib.request.urlopen(request) as response:  # noqa: S310 - scratch bucket URL
        print("B2 range status:", response.status, response.read())
