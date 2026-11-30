"""Settings surface.

The sync database URL existed only so Alembic could use a blocking driver. Now
that Alembic is async there is exactly one database URL, and this test keeps a
second one from creeping back in.
"""

from app.config import get_settings


def test_settings_no_longer_expose_a_sync_database_url():
    assert not hasattr(get_settings(), "SYNC_DATABASE_URL")


def test_database_url_uses_the_async_driver():
    """The engine always runs on asyncpg, whatever form the provider's URL takes.

    `.env` may hold a libpq-style `postgresql://` URL (as `neon env pull`
    writes it); `engine_options` is what turns it into the asyncpg URL.
    """
    from app.database import engine
    from app.db_url import engine_options

    url, _ = engine_options(get_settings().DATABASE_URL)
    assert url.startswith("postgresql+asyncpg://")
    assert engine.url.drivername == "postgresql+asyncpg"


def test_file_store_settings_defaults():
    s = get_settings()
    assert s.FILES_EXPIRY_DAYS == 30
    assert s.FILES_SWEEP_INTERVAL_SECONDS == 900
    assert s.FILES_SWEEP_BATCH == 100
    assert s.CHAT_DOCUMENT_MAX_BYTES_OOXML == 20 * 1024 * 1024
    assert s.CHAT_DOCUMENT_MAX_BYTES_PDF == 50 * 1024 * 1024
    assert s.CHAT_DOCUMENT_MAX_BYTES_TEXT == 10 * 1024 * 1024
    assert s.PREVIEW_TABLE_MAX_ROWS == 200
    assert s.PREVIEW_TABLE_MAX_COLUMNS == 50
    assert s.PREVIEW_TABLE_MAX_SHEETS == 10
    assert s.PREVIEW_WORKER_CPU_SECONDS == 10
    assert s.PREVIEW_WORKER_MEMORY_MB == 512
    assert s.PREVIEW_WORKER_WALL_SECONDS == 20.0
    assert s.PREVIEW_WORKER_MAX_OUTPUT_BYTES == 8 * 1024 * 1024
    assert s.PREVIEW_WORKER_CONCURRENCY == 2
    assert s.STORAGE_S3_LIFECYCLE_ACCESS_KEY_ID == ""
    assert s.STORAGE_S3_LIFECYCLE_SECRET_ACCESS_KEY == ""


def test_gone_exception_is_410():
    from app.utils.errors import AppException, GoneException

    exc = GoneException()
    assert isinstance(exc, AppException)
    assert exc.status_code == 410
    assert exc.detail == "File no longer available"
