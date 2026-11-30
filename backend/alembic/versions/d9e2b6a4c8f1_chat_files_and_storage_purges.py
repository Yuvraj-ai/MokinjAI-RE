"""chat_files and storage_purges

Chat uploads and agent-generated files (30-day expiry, purge tracking) and the table
that records storage keys whose every version must be deleted.

Revision ID: d9e2b6a4c8f1
Revises: c4a9e1f7b3d6
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d9e2b6a4c8f1"
down_revision: Union[str, None] = "c4a9e1f7b3d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chat_files",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("chat_sessions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("message_id", sa.String(36), sa.ForeignKey("chat_messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("execution_id", sa.String(36), sa.ForeignKey("executions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("model_storage_key", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purge_pending", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("purge_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_purge_error", sa.Text(), nullable=True),
    )
    op.create_index("ix_chat_files_workspace_id", "chat_files", ["workspace_id"])
    op.create_index("ix_chat_files_session_id", "chat_files", ["session_id"])
    op.create_index("ix_chat_files_message_id", "chat_files", ["message_id"])
    op.create_index("ix_chat_files_expires_at", "chat_files", ["expires_at"])
    op.create_index(
        "ix_chat_files_purge_pending",
        "chat_files",
        ["purge_pending"],
        postgresql_where=sa.text("purge_pending"),
    )
    op.create_index("ix_chat_files_session_created", "chat_files", ["session_id", "created_at"])

    op.create_table(
        "storage_purges",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purge_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_purge_error", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_storage_purges_pending",
        "storage_purges",
        ["created_at"],
        postgresql_where=sa.text("purged_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_storage_purges_pending", table_name="storage_purges")
    op.drop_table("storage_purges")
    op.drop_index("ix_chat_files_session_created", table_name="chat_files")
    op.drop_index("ix_chat_files_purge_pending", table_name="chat_files")
    op.drop_index("ix_chat_files_expires_at", table_name="chat_files")
    op.drop_index("ix_chat_files_message_id", table_name="chat_files")
    op.drop_index("ix_chat_files_session_id", table_name="chat_files")
    op.drop_index("ix_chat_files_workspace_id", table_name="chat_files")
    op.drop_table("chat_files")
