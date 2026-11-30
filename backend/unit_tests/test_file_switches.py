import logging
from types import SimpleNamespace

import pytest

from app.logging import logger as app_logger
from app.services.file_switches import FileSwitches, resolve_file_switches


@pytest.fixture
def warnings_log(caplog):
    app_logger.addHandler(caplog.handler)
    caplog.set_level(logging.WARNING)
    yield caplog
    app_logger.removeHandler(caplog.handler)


def test_no_attribute_and_none_are_all_off():
    assert resolve_file_switches(SimpleNamespace()) == FileSwitches.off()
    assert resolve_file_switches(SimpleNamespace(files=None)) == FileSwitches.off()


def test_full_dict():
    agent = SimpleNamespace(
        files={"media_upload": ["image"], "document_upload": True, "document_output": True}
    )
    assert resolve_file_switches(agent) == FileSwitches(True, True, True)


def test_media_upload_empty_list_is_off():
    agent = SimpleNamespace(files={"media_upload": [], "document_upload": True})
    assert resolve_file_switches(agent) == FileSwitches(True, False, False)


@pytest.mark.parametrize("value", ["yes", ["image"], 3])
def test_malformed_value_is_all_off_and_warns(value, warnings_log):
    assert resolve_file_switches(SimpleNamespace(files=value)) == FileSwitches.off()
    assert len([r for r in warnings_log.records if "file switches" in r.getMessage()]) == 1


async def test_persisted_files_value_resolves_through_the_agent_row(db_session, test_workspace):
    from app.models.agent import Agent

    on = Agent(
        workspace_id=test_workspace.id, name="On", llm_profile_id=None, system_prompt="",
        params={},
        files={"media_upload": ["image"], "document_upload": True, "document_output": True},
    )
    off = Agent(
        workspace_id=test_workspace.id, name="Off", llm_profile_id=None, system_prompt="",
        params={}, files=None,
    )
    db_session.add_all([on, off])
    await db_session.commit()
    await db_session.refresh(on)
    await db_session.refresh(off)
    assert resolve_file_switches(on) == FileSwitches(True, True, True)
    assert resolve_file_switches(off) == FileSwitches.off()
