"""llm_profiles.provider_connection_id is required

Every writer now creates a connection first (the /llm-providers router; the
old one-model endpoints are retired), so each model must belong to one.
Rows created between the previous revision and this one without a connection
get their own connection first, built from the profile's own key and base URL.

Revision ID: d7b2e9a4c6f1
Revises: c5f9a7e3d1b4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d7b2e9a4c6f1"
down_revision: Union[str, None] = "c5f9a7e3d1b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    orphans = bind.execute(
        sa.text(
            "SELECT id, workspace_id, name, provider, base_url, encrypted_api_key "
            "FROM llm_profiles WHERE provider_connection_id IS NULL"
        )
    ).fetchall()
    for row in orphans:
        # llm_providers.encrypted_api_key is NOT NULL; an empty value marks "no key".
        bind.execute(
            sa.text(
                "INSERT INTO llm_providers (id, workspace_id, name, provider, base_url, encrypted_api_key, status) "
                "VALUES (:id, :ws, :name, :provider, :base_url, :key, 'unconfirmed')"
            ),
            {
                "id": row.id,
                "ws": row.workspace_id,
                "name": row.name,
                "provider": row.provider,
                "base_url": row.base_url,
                "key": row.encrypted_api_key or b"",
            },
        )
        bind.execute(
            sa.text("UPDATE llm_profiles SET provider_connection_id = :id WHERE id = :id"),
            {"id": row.id},
        )
    op.alter_column("llm_profiles", "provider_connection_id", existing_type=sa.String(36), nullable=False)


def downgrade() -> None:
    op.alter_column("llm_profiles", "provider_connection_id", existing_type=sa.String(36), nullable=True)
