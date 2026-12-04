"""Store personal OAuth grants for custom MCP connectors."""

from alembic import op
import sqlalchemy as sa

revision = "71ab6fc20d91"
down_revision = "c7e2a9d4f1b3"


def upgrade():
    op.create_table(
        "connector_grants",
        sa.Column("connector_id", sa.String(36), sa.ForeignKey("connector_instances.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("credentials", sa.LargeBinary()),
        sa.Column("flow_id", sa.String(64)),
        sa.Column("callback", sa.LargeBinary()),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_connector_grants_user_id", "connector_grants", ["user_id"])


def downgrade():
    op.drop_table("connector_grants")
