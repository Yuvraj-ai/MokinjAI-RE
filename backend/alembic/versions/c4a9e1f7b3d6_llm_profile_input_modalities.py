"""llm_profiles.input_modalities

Records what each model accepts (Text always, Image optionally). Existing rows of
the hosted providers (OpenAI, Anthropic, Gemini) are flagged `inputs_unconfirmed`
in `metadata_sources` so the Models page can say the value is not confirmed until a
Sync or an edit. Custom rows are not flagged.

Revision ID: c4a9e1f7b3d6
Revises: b5d1f7a2c9e4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4a9e1f7b3d6"
down_revision: Union[str, None] = "b5d1f7a2c9e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "llm_profiles",
        sa.Column(
            "input_modalities",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("""'["text"]'::jsonb"""),
        ),
    )
    op.execute(
        "UPDATE llm_profiles SET metadata_sources = "
        "coalesce(metadata_sources, '{}'::jsonb) || '{\"inputs_unconfirmed\": true}'::jsonb "
        "WHERE provider IN ('openai', 'anthropic', 'gemini')"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE llm_profiles SET metadata_sources = "
        "NULLIF((metadata_sources - 'inputs_unconfirmed') - 'inputs', '{}'::jsonb) "
        "WHERE metadata_sources IS NOT NULL"
    )
    op.drop_column("llm_profiles", "input_modalities")
