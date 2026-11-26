"""llm_profiles.metadata_sources

Records, per value group (limits, prices), which source filled a model's values,
and whether the context window is a default rather than a confirmed figure.

Revision ID: a3c8e5f1b7d2
Revises: d7b2e9a4c6f1
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a3c8e5f1b7d2"
down_revision: Union[str, None] = "d7b2e9a4c6f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "llm_profiles",
        sa.Column("metadata_sources", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_profiles", "metadata_sources")
