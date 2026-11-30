"""llm_profiles.input_modalities: the column, the migration and its data step.

The migration tests build a scratch database from the migrations only (same technique as
test_schema_parity), so they never touch the hosted database.
"""

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
import pytest_asyncio
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.models.llm_profile import LlmProfile
from unit_tests.conftest import TEST_DATABASE_URL
from unit_tests.factories import make_model

BACKEND_DIR = Path(__file__).resolve().parents[1]
REVISION = "c4a9e1f7b3d6"

_parts = urlsplit(TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
SCRATCH_DB = f"{_parts.path.lstrip('/')}_inputs"
ADMIN_DSN = urlunsplit((_parts.scheme, _parts.netloc, "/postgres", "", ""))
SCRATCH_DSN = urlunsplit((_parts.scheme, _parts.netloc, f"/{SCRATCH_DB}", "", ""))
SCRATCH_URL = urlunsplit(("postgresql+asyncpg", _parts.netloc, f"/{SCRATCH_DB}", "", ""))

_config = Config(str(BACKEND_DIR / "alembic.ini"))
_config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
_script = ScriptDirectory.from_config(_config)
PARENT = _script.get_revision(REVISION).down_revision if any(
    r.revision == REVISION for r in _script.walk_revisions()
) else None

_TYPE_FILL = {
    "text": "'x'",
    "character varying": "'x'",
    "integer": "0",
    "bigint": "0",
    "numeric": "0",
    "double precision": "0",
    "boolean": "false",
    "jsonb": "'{}'::jsonb",
    "json": "'{}'::json",
    "uuid": "gen_random_uuid()",
    "timestamp with time zone": "now()",
    "bytea": "'\\x78'::bytea",
}


def test_model_declares_not_null_jsonb_with_a_server_default():
    col = LlmProfile.__table__.c.input_modalities
    assert col.nullable is False
    assert col.server_default is not None
    assert '["text"]' in str(col.server_default.arg)


async def test_row_inserted_without_a_value_reads_text_only(db_session, test_workspace):
    profile = await make_model(db_session, test_workspace.id)
    await db_session.commit()
    cols = (
        await db_session.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'llm_profiles' AND column_name <> 'input_modalities' "
                "ORDER BY ordinal_position"
            )
        )
    ).scalars().all()
    names = ", ".join(f'"{c}"' for c in cols)
    selected = ", ".join(
        {"id": ":new_id", "model_id": ":new_model"}.get(c, f'"{c}"') for c in cols
    )
    new_id = str(uuid.uuid4())
    await db_session.execute(
        text(
            f"INSERT INTO llm_profiles ({names}) SELECT {selected} FROM llm_profiles WHERE id = :id"
        ),
        {"id": profile.id, "new_id": new_id, "new_model": "another-model"},
    )
    value = (
        await db_session.execute(
            text("SELECT input_modalities FROM llm_profiles WHERE id = :id"), {"id": new_id}
        )
    ).scalar_one()
    assert value == ["text"]


def test_the_chain_has_one_head():
    heads = _script.get_heads()
    assert len(heads) == 1
    chain = {r.revision for r in _script.walk_revisions(base="base", head=heads[0])}
    assert REVISION in chain


# --- migration, on a scratch database -------------------------------------------------


async def _admin(statement: str) -> None:
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


def alembic(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env={**os.environ, "DATABASE_URL": SCRATCH_URL},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"alembic {args} failed:\n{result.stdout}\n{result.stderr}"


async def _insert(conn, table: str, **explicit) -> None:
    """Insert one row; NOT NULL columns without a default that are not named get a typed filler."""
    rows = await conn.fetch(
        "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = $1",
        table,
    )
    values: dict[str, str] = {}
    for key, raw in explicit.items():
        values[key] = raw
    for row in rows:
        name = row["column_name"]
        if name in values or row["is_nullable"] == "YES" or row["column_default"] is not None:
            continue
        values[name] = _TYPE_FILL[row["data_type"]]
    cols = ", ".join(f'"{c}"' for c in values)
    await conn.execute(f'INSERT INTO "{table}" ({cols}) VALUES ({", ".join(values.values())})')


async def seed_parent_rows() -> None:
    conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        await _insert(conn, "users", id="'u1'", email="'u@example.com'")
        await _insert(conn, "workspaces", id="'w1'", name="'w'", owner_id="'u1'")
        specs = [
            ("openai", "'{\"limits\":\"openai\",\"default_window\":true}'::jsonb"),
            ("anthropic", "NULL"),
            ("gemini", "NULL"),
            ("custom", "NULL"),
            ("custom2", "'{\"limits\":\"custom\"}'::jsonb"),
        ]
        for provider, blob in specs:
            kind = "custom" if provider.startswith("custom") else provider
            await _insert(
                conn,
                "llm_providers",
                id=f"'c-{provider}'",
                workspace_id="'w1'",
                name=f"'{provider}'",
                provider=f"'{kind}'",
                encrypted_api_key="'\\x78'::bytea",
                status="'verified'",
            )
            await _insert(
                conn,
                "llm_profiles",
                id=f"'p-{provider}'",
                workspace_id="'w1'",
                name=f"'{provider}'",
                provider=f"'{kind}'",
                model_id=f"'m-{provider}'",
                provider_connection_id=f"'c-{provider}'",
                context_window="1000",
                compaction_at_tokens="800",
                input_price_per_million="0",
                output_price_per_million="0",
                cache_price_per_million="0",
                status="'verified'",
                metadata_sources=blob,
            )
    finally:
        await conn.close()


async def _blobs() -> dict[str, dict | None]:
    conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        rows = await conn.fetch("SELECT id, metadata_sources::text AS blob FROM llm_profiles")
        return {r["id"]: (json.loads(r["blob"]) if r["blob"] is not None else None) for r in rows}
    finally:
        await conn.close()


@pytest_asyncio.fixture
async def scratch():
    await _admin(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
    await _admin(f'CREATE DATABASE "{SCRATCH_DB}"')
    try:
        alembic("upgrade", PARENT)
        await seed_parent_rows()
        yield
    finally:
        await _admin(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')


async def test_upgrade_flags_hosted_rows_and_keeps_existing_keys(scratch):
    alembic("upgrade", REVISION)
    blobs = await _blobs()
    for pid in ("p-openai", "p-anthropic", "p-gemini"):
        assert blobs[pid]["inputs_unconfirmed"] is True
    assert blobs["p-openai"]["limits"] == "openai"
    assert blobs["p-openai"]["default_window"] is True
    conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        values = await conn.fetch("SELECT input_modalities::text AS v FROM llm_profiles")
        assert {json.dumps(json.loads(r["v"])) for r in values} == {'["text"]'}
        nullable = await conn.fetchval(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'llm_profiles' AND column_name = 'input_modalities'"
        )
        assert nullable == "NO"
    finally:
        await conn.close()


async def test_upgrade_leaves_custom_rows_unflagged(scratch):
    alembic("upgrade", REVISION)
    blobs = await _blobs()
    assert blobs["p-custom"] is None
    assert blobs["p-custom2"] == {"limits": "custom"}


async def test_downgrade_restores_the_blobs_and_drops_the_column(scratch):
    alembic("upgrade", REVISION)
    alembic("downgrade", PARENT)
    blobs = await _blobs()
    assert blobs["p-openai"] == {"limits": "openai", "default_window": True}
    assert blobs["p-anthropic"] is None
    assert blobs["p-gemini"] is None
    conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        found = await conn.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'llm_profiles' AND column_name = 'input_modalities'"
        )
        assert found == 0
    finally:
        await conn.close()
