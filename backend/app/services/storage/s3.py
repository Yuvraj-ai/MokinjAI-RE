"""An S3-compatible bucket: AWS S3 or MinIO (ADR-011)."""

import asyncio

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from app.services.storage.base import ObjectNotFoundError, StorageError


_DELETE_BATCH = 1000  # S3 delete_objects accepts at most 1,000 keys per call


class S3Storage:
    """The abstraction's object-storage side, with nothing S3-shaped leaking upward.

    boto3 is synchronous, so every call goes through `asyncio.to_thread`: without it a
    25 MiB upload would block every other request in the process for the transfer.
    """

    name = "s3"

    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str = "",
        region: str = "",
        access_key_id: str,
        secret_access_key: str,
    ):
        self.bucket = bucket
        # Constructing a client makes no network call — the first request is the first
        # operation. That is what lets `get_storage()` be tested with fake credentials
        # and no S3-compatible service present.
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            region_name=region or None,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            # Neon Object Storage only serves path-style requests; Backblaze B2
            # and MinIO accept them as well.
            config=BotoConfig(s3={"addressing_style": "path"}),
        )

    async def upload_file(self, key: str, data: bytes, *, content_type: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.put_object,
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
            )
        except ClientError as exc:
            raise StorageError(f"S3 upload failed for {key!r}: {exc}") from exc

    async def download_file(self, key: str) -> bytes:
        try:
            response = await asyncio.to_thread(
                self._client.get_object, Bucket=self.bucket, Key=key
            )
        except ClientError as exc:
            if _is_missing(exc):
                raise ObjectNotFoundError(key) from exc
            raise StorageError(f"S3 download failed for {key!r}: {exc}") from exc
        return await asyncio.to_thread(response["Body"].read)

    async def delete_file(self, key: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.delete_object, Bucket=self.bucket, Key=key
            )
        except ClientError as exc:
            raise StorageError(f"S3 delete failed for {key!r}: {exc}") from exc

    @property
    def client(self):
        """The boto client, for bucket-level calls (lifecycle backstop, scratch checks)."""
        return self._client

    async def delete_all_versions(self, key: str) -> None:
        """Remove every version and delete marker of exactly `key` (bucket versioning)."""
        try:
            await asyncio.to_thread(self._delete_all_versions_sync, key)
        except ClientError as exc:
            raise StorageError(f"S3 version delete failed for {key!r}: {exc}") from exc

    def _list_versions_of(self, key: str) -> list[dict]:
        """Every version record whose key is exactly `key` (the prefix also matches
        siblings such as `<key>.model`, which must stay)."""
        found: list[dict] = []
        marker: dict = {}
        while True:
            page = self._client.list_object_versions(
                Bucket=self.bucket, Prefix=key, **marker
            )
            for entry in page.get("Versions", []) + page.get("DeleteMarkers", []):
                if entry["Key"] == key:
                    found.append({"Key": key, "VersionId": entry["VersionId"]})
            if not page.get("IsTruncated"):
                return found
            marker = {
                "KeyMarker": page["NextKeyMarker"],
                "VersionIdMarker": page["NextVersionIdMarker"],
            }

    def _delete_all_versions_sync(self, key: str) -> None:
        entries = self._list_versions_of(key)
        if not entries:
            return
        for start in range(0, len(entries), _DELETE_BATCH):
            result = self._client.delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": entries[start : start + _DELETE_BATCH], "Quiet": True},
            )
            if result.get("Errors"):
                raise StorageError(
                    f"S3 version delete reported errors for {key!r}: {result['Errors']}"
                )
        if self._list_versions_of(key):
            raise StorageError(f"S3 versions of {key!r} remain after delete")

    async def copy_file(self, source_key: str, dest_key: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.copy_object,
                Bucket=self.bucket,
                Key=dest_key,
                CopySource={"Bucket": self.bucket, "Key": source_key},
            )
        except ClientError as exc:
            if _is_missing(exc):
                raise ObjectNotFoundError(source_key) from exc
            raise StorageError(f"S3 copy failed for {source_key!r}: {exc}") from exc

    async def exists(self, key: str) -> bool:
        try:
            await asyncio.to_thread(
                self._client.head_object, Bucket=self.bucket, Key=key
            )
        except ClientError as exc:
            if _is_missing(exc):
                return False
            raise StorageError(f"S3 head failed for {key!r}: {exc}") from exc
        return True


def _is_missing(exc: ClientError) -> bool:
    """S3 has no not-found exception; a missing object is a 404 ClientError."""
    return exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404
