import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class StoragePurge(Base):
    """A storage key whose every version must be deleted, written in the same transaction
    as the database change that made the bytes unreachable (library delete, rollbacks).

    No foreign keys: the row must outlive whatever it was created for. The sweeper
    deletes the versions and stamps `purged_at`.
    """

    __tablename__ = "storage_purges"
    __table_args__ = (
        Index(
            "ix_storage_purges_pending",
            "created_at",
            postgresql_where=text("purged_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purge_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_purge_error: Mapped[str | None] = mapped_column(Text, nullable=True)
