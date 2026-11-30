"""Storage test doubles for the file store (area e).

`MemoryStorage` stands in for any `StorageBackend`, so no test needs a bucket or the
repo-root `.env`. The failure switches let a test make the next call fail.
"""

from app.services.storage.base import ObjectNotFoundError, StorageError


class MemoryStorage:
    name = "memory"

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.calls: list[tuple[str, ...]] = []
        self.fail_delete_all_versions = 0  # the next N calls raise StorageError
        self.fail_upload_keys: set[str] = set()
        self.fail_all_uploads = False
        self.fail_upload_nth: int | None = None  # 1-based
        self._uploads = 0

    @property
    def downloads(self) -> list[str]:
        return [call[1] for call in self.calls if call[0] == "download_file"]
    async def upload_file(self, key: str, data: bytes, *, content_type: str) -> None:
        self._uploads += 1
        self.calls.append(("upload_file", key))
        if self.fail_all_uploads or key in self.fail_upload_keys or self._uploads == self.fail_upload_nth:
            raise StorageError(f"upload failed: {key}")
        self.objects[key] = data

    async def download_file(self, key: str) -> bytes:
        self.calls.append(("download_file", key))
        if key not in self.objects:
            raise ObjectNotFoundError(key)
        return self.objects[key]

    async def delete_file(self, key: str) -> None:
        self.calls.append(("delete_file", key))
        self.objects.pop(key, None)

    async def delete_all_versions(self, key: str) -> None:
        self.calls.append(("delete_all_versions", key))
        if self.fail_delete_all_versions > 0:
            self.fail_delete_all_versions -= 1
            raise StorageError(f"delete_all_versions failed: {key}")
        self.objects.pop(key, None)

    async def copy_file(self, source_key: str, dest_key: str) -> None:
        self.calls.append(("copy_file", source_key, dest_key))
        if source_key not in self.objects:
            raise ObjectNotFoundError(source_key)
        self.objects[dest_key] = self.objects[source_key]

    async def exists(self, key: str) -> bool:
        return key in self.objects


def _client_error(status: int, code: str, op: str):
    from botocore.exceptions import ClientError

    return ClientError(
        {"Error": {"Code": code, "Message": code}, "ResponseMetadata": {"HTTPStatusCode": status}},
        op,
    )


class FakeS3Client:
    """A boto3 client double that mimics the S3 response shapes the file store uses.

    `versions` maps a key to its version records (`{"VersionId", "marker"}`); `objects`
    holds the current bytes for head/get/copy. No network is involved.
    """

    def __init__(self, page_size: int = 1000, ignore_deletes: bool = False) -> None:
        self.page_size = page_size
        self.ignore_deletes = ignore_deletes
        self.versions: dict[str, list[dict]] = {}
        self.objects: dict[str, bytes] = {}
        self.delete_calls: list[list[dict]] = []
        self.delete_object_calls: list[dict] = []
        self.copy_calls: list[dict] = []
        self.get_calls: list[dict] = []
        self.delete_errors: list[dict] = []
        self.list_error: Exception | None = None
        self.put_lifecycle: dict | None = None

    def add_versions(self, key: str, count: int, markers: int = 0) -> None:
        records = self.versions.setdefault(key, [])
        for _ in range(count):
            records.append({"VersionId": f"{key}-v{len(records)}", "marker": False})
        for _ in range(markers):
            records.append({"VersionId": f"{key}-m{len(records)}", "marker": True})

    def list_object_versions(self, **kw):
        if self.list_error is not None:
            raise self.list_error
        prefix = kw.get("Prefix", "")
        flat = [
            (key, rec)
            for key in sorted(self.versions)
            if key.startswith(prefix)
            for rec in self.versions[key]
        ]
        start = 0
        if kw.get("KeyMarker"):
            for i, (key, rec) in enumerate(flat):
                if (key, rec["VersionId"]) == (kw["KeyMarker"], kw.get("VersionIdMarker")):
                    start = i + 1
                    break
        page = flat[start : start + self.page_size]
        truncated = start + self.page_size < len(flat)
        response: dict = {
            "IsTruncated": truncated,
            "Versions": [
                {"Key": k, "VersionId": r["VersionId"]} for k, r in page if not r["marker"]
            ],
            "DeleteMarkers": [
                {"Key": k, "VersionId": r["VersionId"]} for k, r in page if r["marker"]
            ],
        }
        if truncated:
            response["NextKeyMarker"] = page[-1][0]
            response["NextVersionIdMarker"] = page[-1][1]["VersionId"]
        return response

    def delete_objects(self, **kw):
        objects = kw["Delete"]["Objects"]
        assert len(objects) <= 1000, "S3 allows at most 1000 keys per delete_objects"
        self.delete_calls.append(list(objects))
        if self.delete_errors:
            return {"Errors": list(self.delete_errors)}
        if not self.ignore_deletes:
            for obj in objects:
                self.versions[obj["Key"]] = [
                    r for r in self.versions.get(obj["Key"], []) if r["VersionId"] != obj["VersionId"]
                ]
        return {}

    def delete_object(self, **kw):
        self.delete_object_calls.append(kw)
        self.objects.pop(kw["Key"], None)
        return {}

    def copy_object(self, **kw):
        self.copy_calls.append(kw)
        source = kw["CopySource"]["Key"]
        if source not in self.objects:
            raise _client_error(404, "NoSuchKey", "CopyObject")
        self.objects[kw["Key"]] = self.objects[source]
        return {}

    def head_object(self, **kw):
        if kw["Key"] not in self.objects:
            raise _client_error(404, "NotFound", "HeadObject")
        return {}

    def get_object(self, **kw):
        import io

        self.get_calls.append(kw)
        if kw["Key"] not in self.objects:
            raise _client_error(404, "NoSuchKey", "GetObject")
        return {"Body": io.BytesIO(self.objects[kw["Key"]])}

    def put_object(self, **kw):
        self.objects[kw["Key"]] = kw["Body"]
        return {}

    def put_bucket_lifecycle_configuration(self, **kw):
        self.put_lifecycle = kw["LifecycleConfiguration"]
        return {}

    def get_bucket_lifecycle_configuration(self, **kw):
        if self.put_lifecycle is None:
            raise _client_error(404, "NoSuchLifecycleConfiguration", "GetBucketLifecycleConfiguration")
        return {"Rules": self.put_lifecycle["Rules"]}
