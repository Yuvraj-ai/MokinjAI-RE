from sqlalchemy.dialects.postgresql import JSONB

from app.models.agent import Agent


def _agent(workspace_id: str, **extra) -> Agent:
    return Agent(
        workspace_id=workspace_id,
        name="files-agent",
        llm_profile_id=None,
        system_prompt="",
        params={},
        **extra,
    )


def test_files_column_is_nullable_jsonb_without_server_default():
    col = Agent.__table__.c.files
    assert col.nullable is True
    assert col.server_default is None
    assert isinstance(col.type, JSONB)


async def test_agent_without_files_reads_none(db_session, test_workspace):
    agent = _agent(test_workspace.id)
    db_session.add(agent)
    await db_session.commit()
    await db_session.refresh(agent)
    assert agent.files is None


async def test_files_round_trips_json(db_session, test_workspace):
    value = {"media_upload": ["image"], "document_upload": True, "document_output": False}
    agent = _agent(test_workspace.id, files=value)
    db_session.add(agent)
    await db_session.commit()
    await db_session.refresh(agent)
    assert agent.files == value
