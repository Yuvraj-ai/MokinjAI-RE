"""chat_messages.openui_repair

Stores the result of repairing a malformed OpenUI reply (attempts, status,
returned statements, error, execution id).

Revision ID: b5d1f7a2c9e4
Revises: a3c8e5f1b7d2
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b5d1f7a2c9e4"
down_revision: Union[str, None] = "a3c8e5f1b7d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "chat_messages",
        sa.Column("openui_repair", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("chat_messages", "openui_repair")
