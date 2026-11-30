"""chat_files and storage_purges: the models, their indexes and the R2 migration.

The migration tests build a scratch database from the migrations only (same technique as
test_llm_profile_input_modalities), so they never touch the hosted database.
"""

import os
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest_asyncio
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.models.agent import Agent
from app.models.chat import ChatMessage, ChatSession
from app.models.chat_file import ChatFile
from app.models.storage_purge import StoragePurge
from unit_tests.conftest import TEST_DATABASE_URL

BACKEND_DIR = Path(__file__).resolve().parents[1]
REVISION = "d9e2b6a4c8f1"

_parts = urlsplit(TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
SCRATCH_DB = f"{_parts.path.lstrip('/')}_files"
ADMIN_DSN = urlunsplit((_parts.scheme, _parts.netloc, "/postgres", "", ""))
SCRATCH_DSN = urlunsplit((_parts.scheme, _parts.netloc, f"/{SCRATCH_DB}", "", ""))
SCRATCH_URL = urlunsplit(("postgresql+asyncpg", _parts.netloc, f"/{SCRATCH_DB}", "", ""))

_config = Config(str(BACKEND_DIR / "alembic.ini"))
_config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
_script = ScriptDirectory.from_config(_config)
_revisions = {r.revision: r for r in _script.walk_revisions()}
PARENT = _revisions[REVISION].down_revision if REVISION in _revisions else None


async def _session_and_message(db_session, workspace_id):
    agent = Agent(workspace_id=workspace_id, name="Helper", llm_profile_id=None, system_prompt="", params={})
    db_session.add(agent)
    await db_session.flush()
    session = ChatSession(workspace_id=workspace_id, agent_id=agent.id)
    db_session.add(session)
    await db_session.flush()
    message = ChatMessage(session_id=session.id, role="user", content="hi")
    db_session.add(message)
    await db_session.flush()
    return session, message


def _file(workspace_id, **extra):
    return ChatFile(
        workspace_id=workspace_id,
        origin="upload",
        category="document",
        filename="a.txt",
        mime_type="text/plain",
        size=1,
        sha256="0" * 64,
        storage_key=f"chat-uploads/{workspace_id}/{uuid.uuid4()}",
        expires_at=text("now()"),
        **extra,
    )


def test_chat_files_columns_nullability_and_defaults():
    cols = ChatFile.__table__.c
    not_null = ["workspace_id", "origin", "category", "filename", "mime_type", "size", "sha256",
                "storage_key", "created_at", "expires_at", "purge_pending", "purge_attempts"]
    nullable = ["session_id", "message_id", "execution_id", "created_by", "model_storage_key",
                "deleted_at", "purged_at", "width", "height", "last_purge_error"]
    for name in not_null:
        assert cols[name].nullable is False, name
    for name in nullable:
        assert cols[name].nullable is True, name
    assert cols.purge_pending.server_default is not None
    assert cols.purge_attempts.server_default is not None
    assert cols.created_at.server_default is not None


async def test_a_row_inserted_with_raw_sql_gets_the_server_defaults(db_session, test_workspace):
    row_id = str(uuid.uuid4())
    await db_session.execute(
        text(
            "INSERT INTO chat_files (id, workspace_id, origin, category, filename, mime_type, size, "
            "sha256, storage_key, expires_at) VALUES (:id, :ws, 'upload', 'document', 'a.txt', "
            "'text/plain', 1, :sha, 'k', now())"
        ),
        {"id": row_id, "ws": test_workspace.id, "sha": "0" * 64},
    )
    row = (
        await db_session.execute(
            text("SELECT purge_pending, purge_attempts, created_at FROM chat_files WHERE id = :id"),
            {"id": row_id},
        )
    ).one()
    assert row.purge_pending is False
    assert row.purge_attempts == 0
    assert row.created_at is not None


async def test_session_delete_sets_session_id_null_and_keeps_the_row(db_session, test_workspace):
    session, _ = await _session_and_message(db_session, test_workspace.id)
    row = _file(test_workspace.id, session_id=session.id)
    db_session.add(row)
    await db_session.commit()
    row_id, session_id = row.id, session.id
    await db_session.execute(text("DELETE FROM chat_sessions WHERE id = :id"), {"id": session.id})
    await db_session.commit()
    db_session.expire_all()
    kept = await db_session.get(ChatFile, row_id)
    assert kept is not None and kept.session_id is None


async def test_message_delete_sets_message_id_null(db_session, test_workspace):
    session, message = await _session_and_message(db_session, test_workspace.id)
    row = _file(test_workspace.id, session_id=session.id, message_id=message.id)
    db_session.add(row)
    await db_session.commit()
    row_id, session_id = row.id, session.id
    await db_session.execute(text("DELETE FROM chat_messages WHERE id = :id"), {"id": message.id})
    await db_session.commit()
    db_session.expire_all()
    kept = await db_session.get(ChatFile, row_id)
    assert kept is not None and kept.message_id is None and kept.session_id == session_id


async def test_workspace_delete_cascades_chat_files(db_session, test_workspace):
    row = _file(test_workspace.id)
    db_session.add(row)
    await db_session.commit()
    row_id = row.id
    await db_session.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": test_workspace.id})
    await db_session.commit()
    db_session.expire_all()
    assert await db_session.get(ChatFile, row_id) is None


async def test_storage_purges_has_no_foreign_keys_and_defaults(db_session):
    assert not StoragePurge.__table__.foreign_keys
    row_id = str(uuid.uuid4())
    await db_session.execute(
        text("INSERT INTO storage_purges (id, storage_key) VALUES (:id, 'k')"), {"id": row_id}
    )
    row = (
        await db_session.execute(
            text("SELECT purge_attempts, created_at, purged_at FROM storage_purges WHERE id = :id"),
            {"id": row_id},
        )
    ).one()
    assert row.purge_attempts == 0 and row.created_at is not None and row.purged_at is None


async def test_indexes_exist(db_session):
    rows = (
        await db_session.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE tablename IN ('chat_files', 'storage_purges')"
            )
        )
    ).all()
    defs = {r.indexname: r.indexdef for r in rows}
    for name in (
        "ix_chat_files_workspace_id",
        "ix_chat_files_session_id",
        "ix_chat_files_message_id",
        "ix_chat_files_expires_at",
        "ix_chat_files_purge_pending",
        "ix_chat_files_session_created",
        "ix_storage_purges_pending",
    ):
        assert name in defs, name
    assert "WHERE purge_pending" in defs["ix_chat_files_purge_pending"]
    assert "WHERE (purged_at IS NULL)" in defs["ix_storage_purges_pending"]
    assert "(session_id, created_at)" in defs["ix_chat_files_session_created"]


# --- chain and migration, on a scratch database ---------------------------------------


def test_the_chain_has_one_head_and_contains_the_revision():
    heads = _script.get_heads()
    assert len(heads) == 1
    chain = {r.revision for r in _script.walk_revisions(base="base", head=heads[0])}
    assert REVISION in chain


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


@pytest_asyncio.fixture
async def scratch():
    await _admin(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
    await _admin(f'CREATE DATABASE "{SCRATCH_DB}"')
    try:
        yield
    finally:
        await _admin(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')


async def _tables() -> set[str]:
    conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        rows = await conn.fetch(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
            "AND table_name IN ('chat_files', 'storage_purges')"
        )
        return {r["table_name"] for r in rows}
    finally:
        await conn.close()


async def test_upgrade_creates_both_tables_and_downgrade_drops_them(scratch):
    assert PARENT is not None
    alembic("upgrade", REVISION)
    assert await _tables() == {"chat_files", "storage_purges"}
    alembic("downgrade", PARENT)
    assert await _tables() == set()
