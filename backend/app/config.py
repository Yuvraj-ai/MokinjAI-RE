from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings
from functools import lru_cache

# Resolve .env from the repository root, not the process CWD. pydantic-settings
# resolves a relative env_file against the CWD, so the same `cd backend` that
# every documented command uses silently skipped the real .env and fell back to
# the defaults below. Alembic (backend/alembic/env.py) resolves .env by its own
# absolute path; both now point at this same repo-root file, so the app and
# Alembic agree on one database.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # Database
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/agentbuilder"

    # Public demo is opt-in and recorded/read-only by default. Setting DEMO_MODELS
    # re-enables the legacy live path for internal testing with dedicated credentials.
    DEMO_ENABLED: bool = False
    DEMO_MODELS: SecretStr = SecretStr("")
    DEMO_EXTRA_MODEL: SecretStr = SecretStr("")

    # Redis
    REDIS_URL: str = "redis://localhost:6379"

    # Public /v1 surface
    PUBLIC_API_RATE_LIMIT_PER_MINUTE: int = 60

    # JWT
    JWT_SECRET_KEY: str = "your-super-secret-key-change-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # LLM Providers
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""


    # Fernet key for LLM and MCP secrets at rest. Generate with Fernet.generate_key().
    LLM_ENCRYPTION_KEY: str = ""
    # Telegram
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_ADMIN_CHAT_ID: str = ""

    # OTP
    OTP_EXPIRY_SECONDS: int = 300

    # Sandbox (ADR-010). These are the limits untrusted code runs under.
    # SANDBOX_BACKEND is "auto" (prefer Docker, fall back to the subprocess),
    # "docker" (require Docker — a deployment can refuse to run un-isolated), or
    # "subprocess" (never touch Docker; what the suite uses where the socket is not
    # reachable).
    SANDBOX_BACKEND: str = "auto"
    SANDBOX_IMAGE: str = "mokinjay-sandbox:1"
    SANDBOX_DOCKER_BIN: str = "docker"
    # The remote daemon. The URL is public but the token is InstaBox's private-port
    # bearer and `SECRET` is our own HMAC; rotating one is independent of the other.
    SANDBOX_DAEMON_URL: str = ""
    SANDBOX_DAEMON_TOKEN: str = ""
    SANDBOX_DAEMON_SECRET: str = ""
    SANDBOX_DAEMON_TIMEOUT_GRACE_SECONDS: float = 30.0
    SANDBOX_MEMORY: str = "256m"
    SANDBOX_CPUS: str = "0.5"
    SANDBOX_OUTPUT_TMPFS_MB: int = 64
    # Headroom added to the output tmpfs of a persist-mode run, on top of the byte cap.
    SANDBOX_OUTPUT_TMPFS_MARGIN_MB: int = 16
    SANDBOX_WORK_TMPFS_MB: int = 64
    SANDBOX_TIMEOUT_SECONDS: float = 30.0
    SANDBOX_KERNEL_GRACE_SECONDS: float = 10.0
    SANDBOX_MAX_RUN_SECONDS: int = 1800
    # Hardening limits (ADR-010). The fsize ceiling equals the upload ceiling; the output
    # caps are the host-side guard on what a run may hand back.
    SANDBOX_PIDS_LIMIT: int = 256
    SANDBOX_ULIMIT_NOFILE: int = 1024
    SANDBOX_ULIMIT_NPROC: int = 4096
    SANDBOX_ULIMIT_FSIZE_BYTES: int = 95 * 1024 * 1024
    SANDBOX_SHM_MB: int = 64
    SANDBOX_OUTPUT_MAX_FILES: int = 50
    SANDBOX_OUTPUT_MAX_TOTAL_BYTES: int = 200 * 1024 * 1024
    # Office image (LibreOffice): image, /app/office tmpfs, confinement mode, job timeout.
    SANDBOX_OFFICE_IMAGE: str = "mokinjay-sandbox-office:1"
    SANDBOX_OFFICE_TMPFS_MB: int = 128
    SANDBOX_OFFICE_CONFINEMENT: Literal["off", "enforce", "required"] = "enforce"
    SANDBOX_OFFICE_TIMEOUT_SECONDS: float = 60.0

    # Cloud file import (OneDrive). The secret never leaves the server; the redirect
    # URI must match the Entra registration exactly, including the API host.
    MS_CLIENT_ID: str = ""
    MS_CLIENT_SECRET: str = ""
    MS_REDIRECT_URI: str = ""

    # App
    BACKEND_HOST: str = "0.0.0.0"
    BACKEND_PORT: int = 8001
    FRONTEND_URL: str = "http://localhost:5173"

    # Object storage (ADR-011). Empty credentials select the filesystem backend; a
    # complete S3 credential set selects object storage. Resolved by
    # app/services/storage/__init__.py:get_storage() and read nowhere else, so the
    # selection rule has exactly one home.
    STORAGE_LOCAL_PATH: str = str(Path(__file__).resolve().parents[1] / "storage")
    STORAGE_S3_BUCKET: str = ""
    STORAGE_S3_ENDPOINT_URL: str = ""
    STORAGE_S3_REGION: str = "us-east-1"
    STORAGE_S3_ACCESS_KEY_ID: str = ""
    STORAGE_S3_SECRET_ACCESS_KEY: str = ""
    # Neon Object Storage (`neon env pull`) writes the AWS-standard names. They
    # fill in any STORAGE_S3_* value left empty; STORAGE_S3_BUCKET still picks
    # the bucket, so these alone never switch storage on.
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    AWS_ENDPOINT_URL_S3: str = ""
    AWS_REGION: str = ""

    # Upload ceiling, enforced while reading the body (Task 5). A handler limit, not a
    # transport limit: see the spec's section 3.
    STORAGE_MAX_UPLOAD_BYTES: int = 95 * 1024 * 1024

    # File store (chat uploads and generated files): expiry, sweeper, chat upload
    # caps, table preview caps, preview worker limits, optional lifecycle key.
    FILES_EXPIRY_DAYS: int = 30
    FILES_SWEEP_INTERVAL_SECONDS: int = 900
    FILES_SWEEP_BATCH: int = 100
    CHAT_DOCUMENT_MAX_BYTES_OOXML: int = 20 * 1024 * 1024
    CHAT_DOCUMENT_MAX_BYTES_PDF: int = 50 * 1024 * 1024
    CHAT_DOCUMENT_MAX_BYTES_TEXT: int = 10 * 1024 * 1024
    PREVIEW_TABLE_MAX_ROWS: int = 200
    PREVIEW_TABLE_MAX_COLUMNS: int = 50
    PREVIEW_TABLE_MAX_SHEETS: int = 10
    PREVIEW_WORKER_CPU_SECONDS: int = 10
    PREVIEW_WORKER_MEMORY_MB: int = 512
    PREVIEW_WORKER_WALL_SECONDS: float = 20.0
    PREVIEW_WORKER_MAX_OUTPUT_BYTES: int = 8 * 1024 * 1024
    PREVIEW_WORKER_CONCURRENCY: int = 2
    # Chat image upload: limits, the image worker and the history token estimate.
    IMAGE_MAX_BYTES: int = 10 * 1024 * 1024
    IMAGE_MAX_PER_MESSAGE: int = 10
    CHAT_DOCUMENT_MAX_PER_MESSAGE: int = 10
    CHAT_STAGE_MAX_FILES: int = 20
    IMAGE_MAX_PIXELS: int = 40_000_000
    IMAGE_MODEL_MAX_SIDE: int = 2000
    IMAGE_WORKER_CPU_SECONDS: int = 10
    IMAGE_WORKER_MEMORY_MB: int = 512
    IMAGE_WORKER_WALL_SECONDS: float = 20.0
    IMAGE_WORKER_MAX_OUTPUT_BYTES: int = 24 * 1024 * 1024
    IMAGE_WORKER_CONCURRENCY: int = 2
    IMAGE_TOKENS_ESTIMATE: int = 85
    IMAGE_TOKENS_ESTIMATE_BY_PROVIDER: dict[str, int] = {}
    # Separate key pair for the B2 lifecycle CLI; empty = use the runtime key.
    STORAGE_S3_LIFECYCLE_ACCESS_KEY_ID: str = ""
    STORAGE_S3_LIFECYCLE_SECRET_ACCESS_KEY: str = ""

    model_config = {"env_file": ENV_FILE, "extra": "ignore"}


@lru_cache()
def get_settings() -> Settings:
    return Settings()
