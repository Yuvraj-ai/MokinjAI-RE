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
