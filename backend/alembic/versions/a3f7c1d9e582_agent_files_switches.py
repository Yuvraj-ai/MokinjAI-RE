"""agents.files

The three file switches of an agent (Image upload, Document upload, Document output).
NULL means all three are off.

Revision ID: a3f7c1d9e582
Revises: d9e2b6a4c8f1
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a3f7c1d9e582"
down_revision: Union[str, None] = "d9e2b6a4c8f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "agents",
        sa.Column("files", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("agents", "files")
