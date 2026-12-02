"""llm_profiles.reasoning_levels

The reasoning levels a model accepts and the API value sent for each.
NULL means no reasoning control.

Revision ID: c7e2a9d4f1b3
Revises: a3f7c1d9e582
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c7e2a9d4f1b3"
down_revision: Union[str, None] = "a3f7c1d9e582"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "llm_profiles",
        sa.Column("reasoning_levels", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_profiles", "reasoning_levels")
