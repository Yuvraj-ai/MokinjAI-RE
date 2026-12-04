import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, LargeBinary, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class ConnectorInstance(Base):
    """A workspace connector from the predefined catalog or a custom MCP server.

    `auth_encrypted` holds a workspace credential or registered OAuth client secret.
    Personal access and refresh tokens live in ConnectorGrant. Shared tool names
    are stored after a successful test. Personal discovery results live with the grant.
    """

    __tablename__ = "connector_instances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    connector_type: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    auth_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'workspace'")
    )
    auth_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    tool_names: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace = relationship("Workspace", back_populates="connector_instances")


class ConnectorGrant(Base):
    """SDK credentials and the sign-in callback, keyed to the actual workspace user."""

    __tablename__ = "connector_grants"

    connector_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("connector_instances.id", ondelete="CASCADE"), primary_key=True,
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True,
    )
    credentials: Mapped[bytes | None] = mapped_column(LargeBinary)
    flow_id: Mapped[str | None] = mapped_column(String(64))
    callback: Mapped[bytes | None] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
