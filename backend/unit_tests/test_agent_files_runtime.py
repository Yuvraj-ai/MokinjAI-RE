"""Run-start sentence for a model that cannot process images (agent files spec R9)."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.agent import Agent
from app.models.chat import ChatMessage, ChatSession
from app.models.execution import Execution
from app.models.llm_profile import LlmProfile
from app.services.agent_runtime import (
    FILE_PROMPT_READ,
    MEDIA_NOTICE_IMAGE,
    media_notice,
    stream_turn,
)
from app.services.file_switches import FileSwitches
from unit_tests.file_tools_helpers import (
    Capture,
    encryption_key,  # noqa: F401  (fixture)
    install_runtime,
    setup_agent,
)

IMAGE_ON = {"media_upload": ["image"], "document_upload": False, "document_output": False}
SENTENCE = "This model cannot process images. Leave any image content alone and say so."


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _turn(workspace, chat_session, execution, *, file_features=True):
    kwargs = {"file_features": True} if file_features else {}
    return [
        event
        async for event in stream_turn(workspace.id, chat_session.id, "hi", execution.id, **kwargs)
    ]


async def _run(db_session, session_factory, workspace, monkeypatch, **setup):
    agent, chat_session, execution = await setup_agent(db_session, workspace, **setup)
    capture = Capture()
    install_runtime(monkeypatch, session_factory, capture=capture)
    events = await _turn(workspace, chat_session, execution)
    assert events
    return capture, agent, events


def test_the_sentence_is_verbatim():
    assert MEDIA_NOTICE_IMAGE == SENTENCE


async def test_prompt_carries_the_sentence_for_a_text_only_model(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, files=IMAGE_ON
    )
    assert MEDIA_NOTICE_IMAGE in capture.prompts[-1]
    assert capture.graph_calls[-1][3]["file_block"] == MEDIA_NOTICE_IMAGE
    assert "read_file" not in [tool.name for tool in capture.tools]


async def test_no_sentence_for_an_image_model(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, files=IMAGE_ON,
        profile_fields={"input_modalities": ["text", "image"]},
    )
    assert MEDIA_NOTICE_IMAGE not in capture.prompts[-1]


async def test_no_sentence_with_media_upload_off(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch,
        files={"document_upload": True},
    )
    assert MEDIA_NOTICE_IMAGE not in capture.prompts[-1]
    assert capture.graph_calls[-1][3]["file_block"].startswith(FILE_PROMPT_READ)


async def test_sentence_joins_the_file_paragraph(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch,
        files={"media_upload": ["image"], "document_upload": True},
    )
    assert capture.graph_calls[-1][3]["file_block"] == (
        FILE_PROMPT_READ + "\n\n" + MEDIA_NOTICE_IMAGE
    )


async def test_model_swapped_after_save_is_honoured(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, agent, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, files=IMAGE_ON
    )
    assert MEDIA_NOTICE_IMAGE in capture.prompts[-1]

    profile = await db_session.get(LlmProfile, agent.llm_profile_id)
    profile.input_modalities = ["text", "image"]
    await db_session.commit()
    chat_session = ChatSession(workspace_id=test_workspace.id, agent_id=agent.id)
    db_session.add(chat_session)
    await db_session.flush()
    execution = Execution(
        workspace_id=test_workspace.id, agent_id=agent.id, status="running",
        trigger_type="chat", input_data={},
    )
    db_session.add(execution)
    await db_session.commit()
    await _turn(test_workspace, chat_session, execution)
    assert MEDIA_NOTICE_IMAGE not in capture.prompts[-1]


async def test_unconfirmed_hosted_model_gets_the_sentence(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, agent, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch, files=IMAGE_ON,
        profile_fields={"metadata_sources": {"inputs_unconfirmed": True}},
    )
    profile = await db_session.get(LlmProfile, agent.llm_profile_id)
    assert profile.metadata_sources["inputs_unconfirmed"] is True
    assert profile.input_modalities == ["text"]
    assert MEDIA_NOTICE_IMAGE in capture.prompts[-1]


async def test_malformed_stored_value_runs_with_switches_off(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, _, events = await _run(
        db_session, session_factory, test_workspace, monkeypatch, files="yes"
    )
    assert events
    assert MEDIA_NOTICE_IMAGE not in capture.prompts[-1]
    assert "read_file" not in [tool.name for tool in capture.tools]
    assert capture.sessions[0].persist_output is False


async def test_playground_path_reads_the_persisted_switches(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    capture, _, _ = await _run(
        db_session, session_factory, test_workspace, monkeypatch,
        files={"document_output": True},
    )
    assert capture.sessions[0].persist_output is True
    assert "write_file" in [tool.name for tool in capture.tools]


async def test_missing_image_input_adds_no_event_or_stored_note(
    db_session, session_factory, test_workspace, monkeypatch, encryption_key
):
    outcomes = []
    for label, fields in (("A", {}), ("B", {"input_modalities": ["text", "image"]})):
        agent, chat_session, execution = await setup_agent(
            db_session, test_workspace, files=IMAGE_ON, profile_fields=fields, label=label
        )
        install_runtime(monkeypatch, session_factory, capture=Capture())
        events = await _turn(test_workspace, chat_session, execution)
        messages = (
            await db_session.execute(
                select(ChatMessage).where(ChatMessage.session_id == chat_session.id)
                .order_by(ChatMessage.created_at)
            )
        ).scalars().all()
        outcomes.append(
            (
                [e["event"] for e in events],
                [e["data"].get("type") for e in events if e["event"] == "activity"],
                [(m.role, m.content, m.activity) for m in messages],
            )
        )
    assert outcomes[0] == outcomes[1]
    banned = {"unavailable", "files_not_delivered"}
    assert not banned & set(outcomes[0][1])


def test_media_notice_is_none_without_switches():
    profile = SimpleNamespace(input_modalities=["text"])
    assert media_notice(None, profile) is None
    assert media_notice(FileSwitches.off(), profile) is None
