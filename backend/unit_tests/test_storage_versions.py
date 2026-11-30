"""S3Storage complete-delete and server-side copy, against the fake client."""

import pytest
from botocore.exceptions import ClientError

from app.services.storage.base import ObjectNotFoundError, StorageError
from app.services.storage.s3 import S3Storage
from unit_tests.fakes_storage import FakeS3Client


def _storage(**fake_kwargs):
    storage = S3Storage(bucket="b", access_key_id="x", secret_access_key="y")
    fake = FakeS3Client(**fake_kwargs)
    storage._client = fake
    return storage, fake


async def test_delete_all_versions_deletes_versions_and_delete_markers_of_the_exact_key():
    storage, fake = _storage()
    fake.add_versions("k", 2, markers=1)
    await storage.delete_all_versions("k")
    assert fake.versions["k"] == []
    assert len(fake.delete_calls) == 1
    assert len(fake.delete_calls[0]) == 3
    assert all(set(e) == {"Key", "VersionId"} for e in fake.delete_calls[0])


async def test_delete_all_versions_does_not_touch_a_key_that_extends_the_prefix():
    storage, fake = _storage()
    fake.add_versions("chat-uploads/ws/id", 2)
    fake.add_versions("chat-uploads/ws/id.model", 2)
    await storage.delete_all_versions("chat-uploads/ws/id")
    assert fake.versions["chat-uploads/ws/id"] == []
    assert len(fake.versions["chat-uploads/ws/id.model"]) == 2


async def test_delete_all_versions_paginates_the_listing():
    storage, fake = _storage(page_size=2)
    fake.add_versions("k", 5)
    await storage.delete_all_versions("k")
    assert fake.versions["k"] == []
    assert sum(len(c) for c in fake.delete_calls) == 5


async def test_delete_all_versions_batches_of_at_most_1000():
    storage, fake = _storage()
    fake.add_versions("k", 2500)
    await storage.delete_all_versions("k")
    assert [len(c) for c in fake.delete_calls] == [1000, 1000, 500]


async def test_delete_all_versions_on_an_absent_key_is_not_an_error():
    storage, fake = _storage()
    await storage.delete_all_versions("missing")
    assert fake.delete_calls == []


async def test_delete_all_versions_raises_when_delete_objects_reports_errors():
    storage, fake = _storage()
    fake.add_versions("k", 1)
    fake.delete_errors = [{"Key": "k", "Code": "AccessDenied"}]
    with pytest.raises(StorageError):
        await storage.delete_all_versions("k")


async def test_delete_all_versions_raises_when_verification_still_finds_versions():
    storage, fake = _storage(ignore_deletes=True)
    fake.add_versions("k", 1)
    with pytest.raises(StorageError):
        await storage.delete_all_versions("k")


async def test_delete_all_versions_wraps_a_client_error():
    storage, fake = _storage()
    fake.list_error = ClientError({"Error": {"Code": "InternalError"}}, "ListObjectVersions")
    with pytest.raises(StorageError):
        await storage.delete_all_versions("k")


async def test_copy_file_uses_server_side_copy_object():
    storage, fake = _storage()
    fake.objects["src"] = b"data"
    await storage.copy_file("src", "dest")
    assert fake.copy_calls == [
        {"Bucket": "b", "Key": "dest", "CopySource": {"Bucket": "b", "Key": "src"}}
    ]
    assert fake.get_calls == []
    assert fake.objects["dest"] == b"data"


async def test_copy_file_of_a_missing_source_raises_object_not_found():
    storage, _ = _storage()
    with pytest.raises(ObjectNotFoundError):
        await storage.copy_file("nope", "dest")


async def test_delete_file_still_issues_a_plain_delete_object():
    storage, fake = _storage()
    fake.objects["k"] = b"x"
    await storage.delete_file("k")
    assert len(fake.delete_object_calls) == 1
    assert fake.delete_calls == []


def test_the_client_property_exposes_the_boto_client():
    storage, fake = _storage()
    assert storage.client is storage._client is fake
