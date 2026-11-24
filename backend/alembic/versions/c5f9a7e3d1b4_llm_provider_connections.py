"""llm provider connections

A provider connection owns the API key and base URL; each existing llm_profiles
row becomes a model of one connection. Existing profiles are grouped by
(workspace, provider, base_url, decrypted key), so profiles that shared a key
share one connection and agents keep working with no edit.

Edge cases in the backfill:
- Two profiles in one group with the same model_id: the later one goes into its
  own extra connection (same name plus " (2)") so the unique
  (provider_connection_id, model_id) constraint holds.
- A key that cannot be decrypted (InvalidToken): that profile gets its own
  connection and the original ciphertext is copied as-is, so nothing is lost.

provider_connection_id stays nullable for now: existing writers still create
profiles without a connection. A later change tightens it to NOT NULL.
llm_profiles.encrypted_api_key and base_url are kept (unused) and made nullable.

Rollback copies key and base_url back onto each profile, then drops the column,
constraint and table.

Revision ID: c5f9a7e3d1b4
Revises: b4e8f6d2c0a3
"""

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from cryptography.fernet import InvalidToken

from app.crypto import decrypt_api_key, encrypt_api_key
from app.services.llm_backfill import ConnectionGroup, group_profiles, split_duplicate_models

revision: str = "c5f9a7e3d1b4"
down_revision: Union[str, None] = "b4e8f6d2c0a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "llm_providers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=True),
        sa.Column("encrypted_api_key", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_llm_providers_workspace_id", "llm_providers", ["workspace_id"])

    op.add_column("llm_profiles", sa.Column("provider_connection_id", sa.String(36), nullable=True))
    op.alter_column("llm_profiles", "encrypted_api_key", existing_type=sa.LargeBinary(), nullable=True)

    _backfill(op.get_bind())

    op.create_foreign_key(
        "fk_llm_profiles_provider_connection_id", "llm_profiles", "llm_providers",
        ["provider_connection_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_index("ix_llm_profiles_provider_connection_id", "llm_profiles", ["provider_connection_id"])
    op.create_unique_constraint(
        "uq_llm_profiles_connection_model", "llm_profiles", ["provider_connection_id", "model_id"]
    )


def _backfill(bind) -> None:
    profiles = sa.table(
        "llm_profiles",
        sa.column("id"), sa.column("workspace_id"), sa.column("provider"), sa.column("model_id"),
        sa.column("base_url"), sa.column("encrypted_api_key", sa.LargeBinary()), sa.column("status"),
        sa.column("created_at"), sa.column("provider_connection_id"),
    )
    providers = sa.table(
        "llm_providers",
        sa.column("id"), sa.column("workspace_id"), sa.column("name"), sa.column("provider"),
        sa.column("base_url"), sa.column("encrypted_api_key", sa.LargeBinary()), sa.column("status"),
    )
    rows = bind.execute(
        sa.select(
            profiles.c.id, profiles.c.workspace_id, profiles.c.provider, profiles.c.model_id,
            profiles.c.base_url, profiles.c.encrypted_api_key, profiles.c.status,
        ).order_by(profiles.c.created_at, profiles.c.id)
    ).all()
    if not rows:
        return

    keys, model_ids, statuses, ciphertext = [], {}, {}, {}
    for pid, ws, provider, model_id, base_url, enc, status in rows:
        raw = bytes(enc) if enc is not None else b""
        try:
            plaintext = decrypt_api_key(raw)
        except (InvalidToken, ValueError):
            # Undecryptable: unique sentinel keeps it in its own group; the original
            # ciphertext is copied unchanged below.
            plaintext = f"\x00undecryptable:{pid}"
        keys.append((pid, ws, provider, base_url, plaintext))
        model_ids[pid] = model_id
        statuses[pid] = status
        ciphertext[pid] = raw

    groups: list[ConnectionGroup] = split_duplicate_models(group_profiles(keys), model_ids)
    for group in groups:
        first = group.profile_ids[0]
        if group.api_key_plaintext.startswith("\x00undecryptable:"):
            enc_key = ciphertext[first]
        else:
            enc_key = encrypt_api_key(group.api_key_plaintext)
        status = "verified" if any(statuses[p] == "verified" for p in group.profile_ids) else "unconfirmed"
        conn_id = str(uuid.uuid4())
        bind.execute(
            sa.insert(providers).values(
                id=conn_id, workspace_id=group.workspace_id, name=group.name, provider=group.provider,
                base_url=group.base_url, encrypted_api_key=enc_key, status=status,
            )
        )
        bind.execute(
            sa.update(profiles).where(profiles.c.id.in_(group.profile_ids)).values(provider_connection_id=conn_id)
        )


def downgrade() -> None:
    op.execute(
        "UPDATE llm_profiles p SET encrypted_api_key = c.encrypted_api_key, base_url = c.base_url "
        "FROM llm_providers c WHERE p.provider_connection_id = c.id"
    )
    op.drop_constraint("uq_llm_profiles_connection_model", "llm_profiles", type_="unique")
    op.drop_index("ix_llm_profiles_provider_connection_id", table_name="llm_profiles")
    op.drop_constraint("fk_llm_profiles_provider_connection_id", "llm_profiles", type_="foreignkey")
    op.drop_column("llm_profiles", "provider_connection_id")
    # Restore NOT NULL only where every row has a key; profiles created after the
    # upgrade without a connection have none, so give them an empty value first.
    op.execute("UPDATE llm_profiles SET encrypted_api_key = '\\x'::bytea WHERE encrypted_api_key IS NULL")
    op.alter_column("llm_profiles", "encrypted_api_key", existing_type=sa.LargeBinary(), nullable=False)
    op.drop_index("ix_llm_providers_workspace_id", table_name="llm_providers")
    op.drop_table("llm_providers")
