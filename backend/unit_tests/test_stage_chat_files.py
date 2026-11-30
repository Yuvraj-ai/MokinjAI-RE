"""Staging chat documents and generated files into /app/data (chat image upload spec R11)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.models.chat import ChatMessage
from app.models.knowledge import DOCUMENT_STATUS_STORED, Document
from app.services import agent_runtime
from app.services.agent_runtime import _sandbox_config, _stage_files, older_files_notice
from app.services.chat_files import select_stage_candidates
from app.services.sandbox.backends import MAX_FILE_BYTES, SandboxConfig
from unit_tests.file_tools_helpers import Capture, encryption_key, install_runtime, setup_agent  # noqa: F401
from unit_tests.image_runtime_helpers import IMAGE_FILES, IMAGE_PROFILE, add_chat_file, use_storage

NOW = datetime.now(timezone.utc)
MIB = 2**20
SENTENCE = "Older files from this conversation exist but were not loaded into /app/data ({n} file(s)). The user can still download them."


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _sent_message(db, session_id):
    message = ChatMessage(session_id=session_id, role="user", content="earlier")
    db.add(message)
    await db.commit()
    return message.id


async def _session(db_session, workspace, **kw):
    agent, chat_session, execution = await setup_agent(db_session, workspace, **kw)
    return agent, chat_session, execution


@pytest.mark.parametrize("eligible,older", [(20, 0), (23, 3)])
async def test_candidates_are_the_twenty_newest_eligible(db_session, test_workspace, memory_storage, eligible, older):
    _, chat_session, _ = await _session(db_session, test_workspace)
    _, other_session, _ = await _session(db_session, test_workspace, label="b")
    message_id = await _sent_message(db_session, chat_session.id)
    good = []
    for i in range(eligible - 2):
        good.append(
            await add_chat_file(
                db_session, memory_storage, test_workspace.id, chat_session.id, category="document",
                message_id=message_id, created_at=NOW + timedelta(seconds=i),
            )
        )
    for i, category in enumerate(("document", "image")):
        good.append(
            await add_chat_file(
                db_session, memory_storage, test_workspace.id, chat_session.id, category=category,
                origin="generated", created_at=NOW + timedelta(seconds=100 + i),
            )
        )
    # Never candidates:
    await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document")  # unsent upload
    await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document", message_id=message_id, deleted_at=NOW)
    await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document", message_id=message_id, expires_at=NOW - timedelta(days=1))
    await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document", message_id=message_id, purged_at=NOW)
    await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="image", message_id=message_id)  # image upload
    await add_chat_file(db_session, memory_storage, test_workspace.id, other_session.id, category="document", origin="generated")
    rows, beyond = await select_stage_candidates(db_session, chat_session.id, limit=20)
    assert len(rows) == min(eligible, 20)
    assert beyond == older
    assert {r.id for r in rows} <= {r.id for r in good}
    assert [r.created_at for r in rows] == sorted((r.created_at for r in rows), reverse=True)


async def test_stage_files_stages_library_and_chat_files_with_unique_names(db_session, test_workspace, memory_storage, monkeypatch):
    _, chat_session, _ = await _session(db_session, test_workspace)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document", filename="a.csv")
    memory_storage.objects["lib/a"] = b"library"
    library = Document(
        id="d1", workspace_id=test_workspace.id, filename="a.csv", file_url="lib/a", file_size=7,
        mime_type="text/csv", status=DOCUMENT_STATUS_STORED,
    )
    use_storage(monkeypatch, memory_storage)
    staging, names, missing = await _stage_files([library], [row])
    assert names == ["a.csv", "a (2).csv"]
    assert missing == []
    assert (staging / "a.csv").read_bytes() == b"library"
    assert (staging / "a (2).csv").read_bytes() == memory_storage.objects[row.storage_key]


async def test_missing_chat_object_is_skipped_and_named(db_session, test_workspace, memory_storage, monkeypatch):
    _, chat_session, _ = await _session(db_session, test_workspace)
    gone = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document", filename="gone.csv", put_objects=False)
    kept = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document", filename="kept.csv")
    use_storage(monkeypatch, memory_storage)
    staging, names, missing = await _stage_files([], [gone, kept])
    assert names == ["kept.csv"]
    assert missing == ["gone.csv"]
    assert not (staging / "gone.csv").exists()


async def test_stage_files_with_only_documents_argument_still_works(db_session, test_workspace, memory_storage, monkeypatch):
    memory_storage.objects["lib/x"] = b"x"
    library = Document(
        id="d2", workspace_id=test_workspace.id, filename="x.txt", file_url="lib/x", file_size=1,
        mime_type="text/plain", status=DOCUMENT_STATUS_STORED,
    )
    use_storage(monkeypatch, memory_storage)
    staging, names, _ = await _stage_files([library])
    assert names == ["x.txt"] and staging is not None
    assert await _stage_files([]) == (None, [], [])


async def test_stage_files_with_only_chat_files_creates_the_directory(db_session, test_workspace, memory_storage, monkeypatch):
    _, chat_session, _ = await _session(db_session, test_workspace)
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id, category="document", filename="only.csv")
    use_storage(monkeypatch, memory_storage)
    staging, names, _ = await _stage_files([], [row])
    assert staging is not None and staging.is_dir()
    assert names == ["only.csv"]


def test_staged_sizes_are_clamped_to_max_file_bytes(monkeypatch):
    config, reserved = _sandbox_config(
        SimpleNamespace(attached_documents=[]), staged_sizes=[MAX_FILE_BYTES * 2]
    )
    expected = SandboxConfig.from_settings().tiered(MAX_FILE_BYTES)
    assert config.memory == expected.memory
    assert reserved == config.memory_mb


def test_sandbox_config_uses_the_largest_staged_file():
    library = SimpleNamespace(attached_documents=[SimpleNamespace(file_size=1)])
    config, reserved = _sandbox_config(library, staged_sizes=[60 * MIB])
    assert config.memory == SandboxConfig.from_settings().tiered(60 * MIB).memory
    assert reserved == config.memory_mb
    none = SimpleNamespace(attached_documents=[])
    config, reserved = _sandbox_config(none)
    assert reserved == 0
    config, reserved = _sandbox_config(none, staged_sizes=[5])
    assert reserved == config.memory_mb > 0


async def _run(db_session, session_factory, workspace, monkeypatch, storage, rows, *, files=IMAGE_FILES):
    _, chat_session, execution = await _session(db_session, workspace, files=files, profile_fields=IMAGE_PROFILE)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    use_storage(monkeypatch, storage)
    staged_calls = []
    original = agent_runtime._stage_files

    async def spy(documents, chat_files=()):
        staged_calls.append(list(chat_files))
        return await original(documents, chat_files)

    monkeypatch.setattr(agent_runtime, "_stage_files", spy)
    message_id = await _sent_message(db_session, chat_session.id)
    made = []
    for spec in rows:
        spec = dict(spec)
        if spec.pop("sent", False):
            spec["message_id"] = message_id
        made.append(await add_chat_file(db_session, storage, workspace.id, chat_session.id, **spec))
    events = [
        e async for e in agent_runtime.stream_turn(
            workspace.id, chat_session.id, "hi", execution.id, file_features=True
        )
    ]
    return capture, staged_calls, made, events


async def test_stream_turn_stages_chat_files_when_a_document_switch_is_on(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    capture, staged, made, events = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage,
        [{"category": "document", "sent": True, "filename": "report.csv"}],
    )
    assert events[-1]["event"] == "done"
    assert [r.id for r in staged[-1]] == [made[0].id]
    assert "Older files from this conversation" not in capture.prompts[-1]
    activity = [e for e in events if e["event"] == "activity" and e["data"].get("type") == "files_staged"]
    assert activity and "report.csv" in activity[0]["data"]["names"]


async def test_nothing_is_staged_when_both_document_switches_are_off(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    capture, staged, _, events = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage,
        [{"category": "document", "sent": True}],
        files={"media_upload": ["image"], "document_upload": False, "document_output": False},
    )
    assert staged[-1] == []
    assert memory_storage.downloads == []


async def test_older_files_sentence_when_more_than_the_cap(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    monkeypatch.setattr(get_settings(), "CHAT_STAGE_MAX_FILES", 2)
    capture, staged, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage,
        [{"category": "document", "sent": True, "created_at": NOW + timedelta(seconds=i)} for i in range(3)],
    )
    assert len(staged[-1]) == 2
    assert SENTENCE.format(n=1) in capture.prompts[-1]
    assert older_files_notice(3) == SENTENCE.format(n=3)


async def test_follow_up_edit_stages_earlier_generated_files(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    files = {"media_upload": ["image"], "document_upload": False, "document_output": True}
    capture, staged, made, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, memory_storage,
        [{"category": "document", "origin": "generated", "filename": "draft.csv"}],
        files=files,
    )
    assert [r.id for r in staged[-1]] == [made[0].id]
