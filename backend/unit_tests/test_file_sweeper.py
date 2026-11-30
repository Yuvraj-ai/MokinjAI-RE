"""The file sweeper (file store spec R16, R21)."""

import asyncio
import importlib
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy import select

from app.models.agent import Agent
from app.models.chat import ChatSession
from app.models.chat_file import ChatFile
from app.models.storage_purge import StoragePurge
from app.services import file_sweeper
from app.services.file_sweeper import (
    SweepResult,
    file_sweep_loop,
    purge_in_background,
    run_sweep,
    sweep_once,
)
from app.services.storage.base import StorageError
from unit_tests.fakes_storage import MemoryStorage

NOW = datetime(2026, 1, 10, tzinfo=timezone.utc)
PAST = NOW - timedelta(days=1)
FUTURE = NOW + timedelta(days=1)
ZERO = SweepResult(0, 0, 0, 0, 0)


async def make_file(session_factory, workspace_id, storage=None, **overrides) -> str:
    n = overrides.pop("n", "1")
    values = dict(
        workspace_id=workspace_id,
        origin="chat_upload",
        category="document",
        filename="a.csv",
        mime_type="text/csv",
        size=3,
        sha256="0" * 64,
        storage_key=f"chat-uploads/{workspace_id}/f{n}",
        expires_at=FUTURE,
    )
    values.update(overrides)
    async with session_factory() as db:
        row = ChatFile(**values)
        db.add(row)
        await db.commit()
        row_id = row.id
    if storage is not None:
        storage.objects[values["storage_key"]] = b"x"
        if values.get("model_storage_key"):
            storage.objects[values["model_storage_key"]] = b"m"
    return row_id


async def get_file(session_factory, row_id) -> ChatFile:
    async with session_factory() as db:
        return (await db.execute(select(ChatFile).where(ChatFile.id == row_id))).scalar_one()


async def sweep(session_factory, storage, batch=100) -> SweepResult:
    async with session_factory() as db:
        return await run_sweep(db, storage, NOW, batch)


def test_no_test_reaches_the_real_sweeper_session():
    import app.database
    from app.services.storage import get_storage as real

    assert file_sweeper.async_session is not app.database.async_session
    for name in (
        "app.services.file_sweeper",
        "app.routers.files",
        "app.routers.playground",
        "app.routers.chat_files",
    ):
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError:
            continue
        found = getattr(module, "get_storage", None)
        if found is not None:
            assert found is not real, name


async def test_step_one_marks_expired_rows_pending(session_factory, test_workspace):
    row_id = await make_file(session_factory, test_workspace.id, expires_at=PAST)
    async with session_factory() as db:
        result = await run_sweep(db, MemoryStorage(), NOW, 0)
    row = await get_file(session_factory, row_id)
    assert row.purge_pending is True
    assert result.marked_expired == 1
    assert row.deleted_at is None


async def test_an_unexpired_active_row_is_untouched(session_factory, test_workspace):
    storage = MemoryStorage()
    row_id = await make_file(session_factory, test_workspace.id, storage)
    result = await sweep(session_factory, storage)
    row = await get_file(session_factory, row_id)
    assert (row.purge_pending, row.purged_at) == (False, None)
    assert result == ZERO


async def test_step_two_purges_both_keys_and_sets_purged_at(session_factory, test_workspace):
    storage = MemoryStorage()
    row_id = await make_file(
        session_factory,
        test_workspace.id,
        storage,
        purge_pending=True,
        model_storage_key="chat-uploads/w/f1.model",
    )
    result = await sweep(session_factory, storage)
    row = await get_file(session_factory, row_id)
    assert storage.objects == {}
    assert row.purged_at is not None and row.purge_pending is False
    assert result.files_purged == 1


async def test_tombstone_rows_remain_after_purge(session_factory, test_workspace):
    storage = MemoryStorage()
    row_id = await make_file(session_factory, test_workspace.id, storage, purge_pending=True)
    await sweep(session_factory, storage)
    assert (await get_file(session_factory, row_id)).id == row_id


async def test_a_second_run_does_nothing(session_factory, test_workspace):
    storage = MemoryStorage()
    await make_file(session_factory, test_workspace.id, storage, purge_pending=True)
    await sweep(session_factory, storage)
    calls = list(storage.calls)
    second = await sweep(session_factory, storage)
    assert second == ZERO
    assert storage.calls == calls


async def test_a_storage_error_leaves_the_row_pending_and_counts_the_attempt(
    session_factory, test_workspace, monkeypatch
):
    storage = MemoryStorage()
    storage.fail_delete_all_versions = 1
    row_id = await make_file(session_factory, test_workspace.id, storage, purge_pending=True)
    logger = MagicMock()
    monkeypatch.setattr(file_sweeper, "logger", logger)
    result = await sweep(session_factory, storage)
    row = await get_file(session_factory, row_id)
    assert row.purge_attempts == 1
    assert "delete_all_versions failed" in row.last_purge_error
    assert row.purge_pending is True and row.purged_at is None
    assert result.files_failed == 1
    logger.warning.assert_called_once()
    logger.error.assert_not_called()


async def test_the_fifth_failed_attempt_logs_an_error(session_factory, test_workspace, monkeypatch):
    storage = MemoryStorage()
    storage.fail_delete_all_versions = 1
    await make_file(
        session_factory, test_workspace.id, storage, purge_pending=True, purge_attempts=4
    )
    logger = MagicMock()
    monkeypatch.setattr(file_sweeper, "logger", logger)
    await sweep(session_factory, storage)
    logger.error.assert_called_once()
    logger.warning.assert_not_called()


async def test_a_failed_row_is_retried_and_purged_on_the_next_sweep(session_factory, test_workspace):
    storage = MemoryStorage()
    storage.fail_delete_all_versions = 1
    row_id = await make_file(session_factory, test_workspace.id, storage, purge_pending=True)
    await sweep(session_factory, storage)
    second = await sweep(session_factory, storage)
    assert second.files_purged == 1
    assert (await get_file(session_factory, row_id)).purged_at is not None


async def test_a_purge_that_fails_after_the_first_key_is_repeated_whole(session_factory, test_workspace):
    storage = MemoryStorage()
    original = storage.delete_all_versions
    state = {"n": 0}

    async def flaky(key):
        state["n"] += 1
        if state["n"] == 2:
            raise StorageError("second key failed")
        await original(key)

    storage.delete_all_versions = flaky
    row_id = await make_file(
        session_factory,
        test_workspace.id,
        storage,
        purge_pending=True,
        model_storage_key="chat-uploads/w/f1.model",
    )
    first = await sweep(session_factory, storage)
    assert first.files_failed == 1
    assert (await get_file(session_factory, row_id)).purged_at is None
    second = await sweep(session_factory, storage)
    assert second.files_purged == 1
    assert storage.objects == {}
    assert (await get_file(session_factory, row_id)).purged_at is not None


async def test_two_sweeps_at_once_do_not_purge_the_same_row_twice(session_factory, test_workspace):
    storage = MemoryStorage()
    entered, release = asyncio.Event(), asyncio.Event()
    deleted: list[str] = []

    async def slow(key):
        deleted.append(key)
        entered.set()
        await release.wait()
        storage.objects.pop(key, None)

    storage.delete_all_versions = slow
    row_id = await make_file(session_factory, test_workspace.id, storage, purge_pending=True)

    task_a = asyncio.create_task(sweep(session_factory, storage))
    await asyncio.wait_for(entered.wait(), 5)
    result_b = await asyncio.wait_for(sweep(session_factory, storage), 5)
    assert result_b == ZERO
    release.set()
    result_a = await asyncio.wait_for(task_a, 5)
    assert result_a.files_purged == 1
    assert deleted == [f"chat-uploads/{test_workspace.id}/f1"]
    assert (await get_file(session_factory, row_id)).purged_at is not None


async def test_sweeps_and_a_user_delete_do_not_block_on_expired_rows(session_factory, test_workspace):
    """Expired rows are marked and committed before any storage call, so a second sweep
    and a user delete finish while the first sweep is still inside a storage call."""
    from app.services.chat_files import mark_session_files_deleted

    storage = MemoryStorage()
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow(key):
        entered.set()
        await release.wait()
        storage.objects.pop(key, None)

    storage.delete_all_versions = slow
    first = await make_file(session_factory, test_workspace.id, storage, expires_at=PAST, n="1")
    async with session_factory() as db:
        agent = Agent(
            workspace_id=test_workspace.id, name="A", llm_profile_id=None, system_prompt="", params={}
        )
        db.add(agent)
        await db.commit()
        chat = ChatSession(workspace_id=test_workspace.id, agent_id=agent.id)
        db.add(chat)
        await db.commit()
        chat_id = chat.id
    second = await make_file(
        session_factory, test_workspace.id, storage, expires_at=PAST, n="2", session_id=chat_id
    )

    task_a = asyncio.create_task(sweep(session_factory, storage))
    await asyncio.wait_for(entered.wait(), 5)

    async def other_sweep():
        async with session_factory() as db:
            return await run_sweep(db, MemoryStorage(), NOW, 100)

    async def user_delete():
        async with session_factory() as db:
            count = await mark_session_files_deleted(db, chat_id, NOW)
            await db.commit()
            return count

    await asyncio.wait_for(asyncio.gather(other_sweep(), user_delete()), 5)
    release.set()
    await asyncio.wait_for(task_a, 5)
    for row_id in (first, second):
        assert (await get_file(session_factory, row_id)).purged_at is not None


async def test_batch_limits_rows_per_sweep(session_factory, test_workspace):
    storage = MemoryStorage()
    for n in range(5):
        await make_file(session_factory, test_workspace.id, storage, purge_pending=True, n=str(n))
    assert (await sweep(session_factory, storage, batch=2)).files_purged == 2
    assert (await sweep(session_factory, storage, batch=2)).files_purged == 2
    assert (await sweep(session_factory, storage, batch=2)).files_purged == 1


async def test_library_purges_are_swept_the_same_way(session_factory):
    storage = MemoryStorage()
    storage.objects["workspaces/w/files/d1"] = b"x"
    storage.objects["workspaces/w/files/d2"] = b"x"
    async with session_factory() as db:
        db.add_all(
            [
                StoragePurge(storage_key="workspaces/w/files/d1"),
                StoragePurge(storage_key="workspaces/w/files/d2"),
            ]
        )
        await db.commit()
    storage.fail_delete_all_versions = 1
    first = await sweep(session_factory, storage)
    assert (first.library_purged, first.library_failed) == (1, 1)
    async with session_factory() as db:
        rows = (await db.execute(select(StoragePurge))).scalars().all()
    failed = [r for r in rows if r.purged_at is None]
    assert len(failed) == 1 and failed[0].purge_attempts == 1 and failed[0].last_purge_error
    second = await sweep(session_factory, storage)
    assert second.library_purged == 1 and storage.objects == {}


async def test_sweep_once_opens_its_own_session_and_purges(session_factory, test_workspace):
    storage = MemoryStorage()
    row_id = await make_file(session_factory, test_workspace.id, storage, expires_at=PAST)
    # sweep_once uses the real clock; the row expired a year before any real "now".
    async with session_factory() as db:
        row = (await db.execute(select(ChatFile).where(ChatFile.id == row_id))).scalar_one()
        row.expires_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
        await db.commit()
    result = await sweep_once(storage)
    assert result.files_purged == 1
    assert (await get_file(session_factory, row_id)).purged_at is not None


async def test_purge_in_background_swallows_and_logs_errors(monkeypatch):
    logger = MagicMock()
    monkeypatch.setattr(file_sweeper, "logger", logger)
    monkeypatch.setattr(file_sweeper, "sweep_once", AsyncMock(side_effect=RuntimeError("boom")))
    await purge_in_background()
    logger.exception.assert_called_once()


async def test_loop_keeps_running_after_a_failed_iteration(monkeypatch):
    monkeypatch.setattr(file_sweeper, "logger", MagicMock())
    mock = AsyncMock(side_effect=[RuntimeError("db down"), ZERO])
    monkeypatch.setattr(file_sweeper, "sweep_once", mock)

    async def no_sleep(_):
        return None

    await file_sweep_loop(1, iterations=2, sleep=no_sleep)
    assert mock.await_count == 2


async def test_lifespan_starts_and_cancels_the_sweep_task(monkeypatch):
    import app.main as main

    events = {"started": 0, "cancelled": 0}

    async def fake_loop(interval):
        events["started"] += 1
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            events["cancelled"] += 1
            raise

    monkeypatch.setattr(main, "file_sweep_loop", fake_loop)
    async with main.app.router.lifespan_context(main.app):
        await asyncio.sleep(0)
        assert events["started"] == 1
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert events["cancelled"] == 1
