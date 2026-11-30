"""The storage abstraction (ADR-011).

`get_storage()` is the only reader of the storage settings. Object storage when a bucket
and a key pair are configured; the local filesystem otherwise. The interface is a
structural Protocol, so a test double needs no import from this package.
"""

from app.config import get_settings
from app.services.storage.base import (
    ObjectNotFoundError,
    StorageBackend,
    StorageError,
    build_chat_upload_key,
    build_chat_upload_model_key,
    build_generated_key,
    build_storage_key,
)
from app.services.storage.filesystem import FilesystemStorage
from app.services.storage.s3 import S3Storage

__all__ = [
    "FilesystemStorage",
    "ObjectNotFoundError",
    "S3Storage",
    "StorageBackend",
    "StorageError",
    "build_chat_upload_key",
    "build_chat_upload_model_key",
    "build_generated_key",
    "build_storage_key",
    "get_storage",
]


def s3_settings() -> dict | None:
    """Constructor kwargs for `S3Storage` from the settings, or None when not configured."""
    settings = get_settings()
    access_key = settings.STORAGE_S3_ACCESS_KEY_ID or settings.AWS_ACCESS_KEY_ID
    secret_key = settings.STORAGE_S3_SECRET_ACCESS_KEY or settings.AWS_SECRET_ACCESS_KEY
    if not (settings.STORAGE_S3_BUCKET and access_key and secret_key):
        return None
    explicit = settings.STORAGE_S3_ACCESS_KEY_ID and settings.STORAGE_S3_SECRET_ACCESS_KEY
    return {
        "bucket": settings.STORAGE_S3_BUCKET,
        # An explicit key pair keeps its own endpoint and region, so Neon's
        # AWS_* values never redirect a configured B2/MinIO bucket.
        "endpoint_url": settings.STORAGE_S3_ENDPOINT_URL or ("" if explicit else settings.AWS_ENDPOINT_URL_S3),
        "region": (settings.AWS_REGION if not explicit and settings.AWS_REGION else settings.STORAGE_S3_REGION),
        "access_key_id": access_key,
        "secret_access_key": secret_key,
    }


def get_storage() -> StorageBackend:
    """The configured backend.

    Credential completeness rather than an explicit switch, so an empty `.env` can only
    ever select the backend that works with an empty `.env` (ADR-011).
    """
    kwargs = s3_settings()
    if kwargs is not None:
        return S3Storage(**kwargs)
    return FilesystemStorage(get_settings().STORAGE_LOCAL_PATH)
