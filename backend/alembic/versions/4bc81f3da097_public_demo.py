"""Store temporary demo access and protected example IDs."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "4bc81f3da097"
down_revision = "71ab6fc20d91"


def upgrade():
    op.add_column("users", sa.Column("demo_expires_at", sa.DateTime(timezone=True)))
    op.add_column("users", sa.Column("demo_runs", sa.Integer()))
    op.add_column("users", sa.Column("demo_locked_ids", postgresql.JSONB()))
    op.create_index(
        "ix_users_demo_expires_at", "users", ["demo_expires_at"],
        postgresql_where=sa.text("demo_expires_at IS NOT NULL"),
    )


def downgrade():
    op.drop_index("ix_users_demo_expires_at", table_name="users")
    op.drop_column("users", "demo_runs")
    op.drop_column("users", "demo_locked_ids")
    op.drop_column("users", "demo_expires_at")
