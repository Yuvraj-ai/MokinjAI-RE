import pytest

from app.models.agent import Agent
from app.services.agent_composition import (
    AgentInput,
    CompositionError,
    FieldError,
    saved_input,
    validate_agent,
)
from unit_tests.factories import build_model


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


async def _profile(db_session, workspace):
    profile = build_model(workspace.id, name="Primary")
    db_session.add(profile)
    await db_session.commit()
    return profile


def _input(profile_id: str, **extra) -> AgentInput:
    return AgentInput(
        name="A", description=None, llm_profile_id=profile_id, system_prompt="You help.",
        source_prompt_id=None, params={}, structured_output_id=None, web_search=None,
        **extra,
    )


async def test_validate_returns_the_normalised_files(db_session, test_workspace):
    profile = await _profile(db_session, test_workspace)
    validated = await validate_agent(
        db_session, test_workspace.id, _input(profile.id, files={"document_upload": True}),
        agent_id=None,
    )
    assert validated.files == {
        "media_upload": [], "document_upload": True, "document_output": False,
    }
    plain = await validate_agent(
        db_session, test_workspace.id, _input(profile.id), agent_id=None
    )
    assert plain.files is None


async def test_invalid_files_raise_a_composition_error(db_session, test_workspace):
    profile = await _profile(db_session, test_workspace)
    with pytest.raises(CompositionError) as exc:
        await validate_agent(
            db_session, test_workspace.id,
            _input(profile.id, files={"media_upload": ["audio"]}), agent_id=None,
        )
    assert FieldError("files.media_upload", "accepts only image") in exc.value.errors


async def test_text_only_model_with_image_on_validates(db_session, test_workspace):
    profile = await _profile(db_session, test_workspace)
    validated = await validate_agent(
        db_session, test_workspace.id,
        _input(profile.id, files={"media_upload": ["image"]}), agent_id=None,
    )
    assert validated.files["media_upload"] == ["image"]


async def _saved_agent(db_session, workspace, files):
    profile = await _profile(db_session, workspace)
    agent = Agent(
        workspace_id=workspace.id, name="Saved", llm_profile_id=profile.id,
        system_prompt="Be brief.", params={}, files=files,
    )
    db_session.add(agent)
    await db_session.commit()
    await db_session.refresh(agent)
    return agent


async def test_saved_input_does_not_carry_files(db_session, test_workspace):
    agent = await _saved_agent(
        db_session, test_workspace,
        {"media_upload": ["image"], "document_upload": True, "document_output": True},
    )
    assert (await saved_input(db_session, agent)).files is None


async def test_revalidating_an_agent_with_malformed_files_does_not_raise(
    db_session, test_workspace
):
    agent = await _saved_agent(db_session, test_workspace, "yes")
    data = await saved_input(db_session, agent)
    validated = await validate_agent(db_session, test_workspace.id, data, agent_id=agent.id)
    assert validated.files is None
