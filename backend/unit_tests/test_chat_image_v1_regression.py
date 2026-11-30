"""/v1 regression extension for the chat image upload path (design section 5.2).

A /v1-style turn (the defaults of `stream_turn`) never sees image history, attachment ids
or chat-file staging, and the public router stays unaware of all of it.
"""
from pathlib import Path

import pytest

import app.routers.public as public_router
from app.models.chat import ChatMessage
from app.routers.public import PublicChatRequest
from app.services import agent_runtime
from unit_tests.file_tools_helpers import Capture, encryption_key, install_runtime, setup_agent  # noqa: F401
from unit_tests.image_runtime_helpers import IMAGE_FILES, IMAGE_PROFILE, add_chat_file, use_storage
from unit_tests.file_samples import pdf_bytes
from unit_tests.image_samples import real_jpeg

NOTES = ("An earlier image", "Older files from this conversation", "[The user attached files without a message.]")


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _history_with_image(db, workspace, chat_session, storage):
    user = ChatMessage(session_id=chat_session.id, role="user", content="earlier")
    db.add(user)
    await db.flush()
    db.add(ChatMessage(session_id=chat_session.id, role="assistant", content="seen", status="completed"))
    await db.commit()
    await add_chat_file(db, storage, workspace.id, chat_session.id, message_id=user.id, model_data=real_jpeg(8, 8))


async def test_v1_style_turn_over_a_session_with_image_history_is_plain_strings(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution = await setup_agent(
        db_session, test_workspace, files=IMAGE_FILES, profile_fields=IMAGE_PROFILE
    )
    await _history_with_image(db_session, test_workspace, chat_session, memory_storage)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    use_storage(monkeypatch, memory_storage)
    events = [e async for e in agent_runtime.stream_turn(test_workspace.id, chat_session.id, "hi", execution.id)]
    assert events[-1]["event"] == "done"
    assert [m.content for m in capture.payloads[-1]["messages"]] == ["earlier", "seen", "hi"]
    assert memory_storage.downloads == []
    for note in NOTES:
        assert note not in capture.prompts[-1]


async def test_attachment_ids_without_file_features_link_nothing(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    _, chat_session, execution = await setup_agent(
        db_session, test_workspace, files=IMAGE_FILES, profile_fields=IMAGE_PROFILE
    )
    row = await add_chat_file(db_session, memory_storage, test_workspace.id, chat_session.id)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    use_storage(monkeypatch, memory_storage)
    events = [
        e
        async for e in agent_runtime.stream_turn(
            test_workspace.id, chat_session.id, "hi", execution.id, attachment_ids=[row.id]
        )
    ]
    assert events[-1]["event"] == "done"
    await db_session.refresh(row)
    assert row.message_id is None
    assert capture.payloads[-1]["messages"][-1].content == "hi"
    assert memory_storage.downloads == []


def test_public_request_has_no_attachment_field():
    names = list(PublicChatRequest.model_fields)
    assert "attachment_ids" not in names
    assert not [n for n in names if "attach" in n or "image" in n]


def test_public_router_source_is_unaware_of_attachments():
    source = Path(public_router.__file__).read_text()
    for word in ("attachment_ids", "file_features", "media_history"):
        assert word not in source


async def test_v1_style_turn_does_not_stage_chat_files(
    db_session, session_factory, test_workspace, monkeypatch, memory_storage, encryption_key
):
    files = {**IMAGE_FILES, "document_output": True}
    real_stage, real_plan = agent_runtime._stage_files, agent_runtime._plan_slot

    async def run(with_chat_files: bool):
        _, chat_session, execution = await setup_agent(
            db_session, test_workspace, files=files, profile_fields=IMAGE_PROFILE, label="x" if with_chat_files else "y"
        )
        if with_chat_files:
            message = ChatMessage(session_id=chat_session.id, role="user", content="sent")
            db_session.add(message)
            await db_session.commit()
            await add_chat_file(
                db_session, memory_storage, test_workspace.id, chat_session.id, category="document",
                message_id=message.id, data=pdf_bytes(),
            )
            await add_chat_file(
                db_session, memory_storage, test_workspace.id, chat_session.id, category="document", origin="generated",
            )
        capture = Capture()
        install_runtime(monkeypatch, session_factory, capture=capture)
        use_storage(monkeypatch, memory_storage)
        staged, candidates, slots = [], [], []
        original_stage = real_stage
        original_plan = real_plan

        async def spy_stage(documents, chat_files=()):
            staged.append(list(chat_files))
            return await original_stage(documents, chat_files)

        async def spy_candidates(*args, **kwargs):
            candidates.append(1)
            raise AssertionError("candidates must not be selected for a /v1-style turn")

        def spy_plan(*args, **kwargs):
            result = original_plan(*args, **kwargs)
            slots.append(result[1])
            return result

        monkeypatch.setattr(agent_runtime, "_stage_files", spy_stage)
        monkeypatch.setattr(agent_runtime, "select_stage_candidates", spy_candidates)
        monkeypatch.setattr(agent_runtime, "_plan_slot", spy_plan)
        events = [e async for e in agent_runtime.stream_turn(test_workspace.id, chat_session.id, "hi", execution.id)]
        assert events[-1]["event"] == "done"
        return capture, staged, candidates, slots

    capture, staged, candidates, slots = await run(True)
    assert candidates == []
    assert staged == [[]]
    assert memory_storage.downloads == []
    assert "Older files from this conversation" not in capture.prompts[-1]
    _, _, _, baseline_slots = await run(False)
    assert slots == baseline_slots


async def test_v1_session_cannot_receive_uploads(
    client, auth_headers, db_session, test_workspace, test_user, memory_storage
):
    from app.models.agent import Agent
    from app.models.chat import ChatSession
    from app.services.api_keys import create_key
    from unit_tests.factories import build_model
    from unit_tests.image_samples import real_png

    profile = build_model(test_workspace.id, name="vision", input_modalities=["text", "image"])
    db_session.add(profile)
    await db_session.flush()
    agent = Agent(
        workspace_id=test_workspace.id, name="V1", llm_profile_id=profile.id, system_prompt="", params={}, files=IMAGE_FILES
    )
    db_session.add(agent)
    await db_session.commit()
    key, _ = await create_key(db_session, workspace_id=test_workspace.id, user_id=test_user.id, name="K")
    session = ChatSession(workspace_id=test_workspace.id, agent_id=agent.id, api_key_id=key.id)
    db_session.add(session)
    await db_session.commit()
    res = await client.post(
        f"/api/workspaces/{test_workspace.id}/playground/sessions/{session.id}/files",
        files={"file": ("a.png", real_png(), "image/png")},
        headers=auth_headers,
    )
    assert res.status_code == 404
    assert memory_storage.objects == {}
