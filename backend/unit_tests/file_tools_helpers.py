"""Shared helpers for the file-tools tests (plan Task 0 onwards).

Nothing here starts a container: `DockerLikeSession` reports `uses_docker` without a
backend, and the runtime's graph is replaced by a recording fake.
"""

from dataclasses import dataclass, field
from typing import Any

import pytest
from cryptography.fernet import Fernet
from langchain_core.messages import AIMessage

from app.config import get_settings
from app.models.agent import Agent, AgentDocument
from app.models.chat import ChatSession
from app.models.execution import Execution
from app.models.knowledge import DOCUMENT_STATUS_STORED, Document
from app.services import agent_runtime
from app.services.sandbox import InMemoryToolSource, SandboxSession
from app.services.sandbox.backends import SandboxConfig
from unit_tests.factories import build_model

# Today's `execute_python` description, verbatim. `/v1` and agents without file features
# must keep seeing exactly this text.
LEGACY_PYTHON_DESCRIPTION = (
    "Run Python to inspect or transform the files attached to this agent. "
    "Mounted read-only in /app/data: {mounted}. "
    "/app/work is writable scratch; files written to /app/output are captured "
    "and returned by name. pandas, openpyxl, python-docx and pypdf are "
    "installed. There is no network. Print summaries and aggregates, not whole "
    "dataframes or whole files. An exception returns its traceback verbatim. "
    "The default timeout is 30 seconds."
)


def legacy_python_description(mounted: str = "none") -> str:
    return LEGACY_PYTHON_DESCRIPTION.format(mounted=mounted)


@pytest.fixture
def encryption_key():
    settings = get_settings()
    previous = getattr(settings, "LLM_ENCRYPTION_KEY", "")
    settings.LLM_ENCRYPTION_KEY = Fernet.generate_key().decode()
    yield settings.LLM_ENCRYPTION_KEY
    settings.LLM_ENCRYPTION_KEY = previous


class DockerLikeSession(SandboxSession):
    """A session configured for Docker that never starts one."""

    def __init__(self, **kwargs):
        kwargs.setdefault("config", SandboxConfig(backend="docker"))
        kwargs.setdefault("tools", InMemoryToolSource({}))
        super().__init__(**kwargs)
        self.persist_output = False
        self.started_specs: list[Any] = []


@dataclass
class Capture:
    sessions: list[DockerLikeSession] = field(default_factory=list)
    graph_calls: list[tuple] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    payloads: list[dict] = field(default_factory=list)

    @property
    def tools(self) -> list:
        return self.graph_calls[-1][2]


class FakeGraph:
    def __init__(self, capture: Capture):
        self._capture = capture

    async def astream_events(self, payload, version):
        self._capture.payloads.append(payload)
        yield {
            "event": "on_chain_end",
            "name": "LangGraph",
            "parent_ids": [],
            "metadata": {},
            "data": {"output": {"messages": [AIMessage(content="ok")]}},
        }


async def setup_agent(db_session, workspace, *, attach: list[str] = ()):
    profile = build_model(workspace.id, name="Primary")
    db_session.add(profile)
    await db_session.flush()
    agent = Agent(
        workspace_id=workspace.id,
        name="Filer",
        llm_profile_id=profile.id,
        system_prompt="Be brief.",
        params={},
    )
    db_session.add(agent)
    await db_session.flush()
    for name in attach:
        document = Document(
            workspace_id=workspace.id,
            filename=name,
            file_url=f"workspaces/x/files/{name}",
            file_size=10,
            mime_type="text/plain",
            status=DOCUMENT_STATUS_STORED,
        )
        db_session.add(document)
        await db_session.flush()
        db_session.add(AgentDocument(agent_id=agent.id, document_id=document.id))
    chat_session = ChatSession(workspace_id=workspace.id, agent_id=agent.id)
    db_session.add(chat_session)
    await db_session.flush()
    execution = Execution(
        workspace_id=workspace.id,
        agent_id=agent.id,
        status="running",
        trigger_type="chat",
        input_data={},
    )
    db_session.add(execution)
    await db_session.commit()
    await db_session.refresh(agent)
    await db_session.refresh(chat_session)
    await db_session.refresh(execution)
    return agent, chat_session, execution


def install_runtime(monkeypatch, session_factory, *, capture: Capture) -> None:
    monkeypatch.setattr("app.services.agent_runtime.async_session", session_factory)

    def make_session(config, validated, data_dir):
        session = DockerLikeSession(
            data_dir=data_dir,
            tools=InMemoryToolSource({row.name: row.code for row in validated.workspace_tools}),
        )
        capture.sessions.append(session)
        return session

    monkeypatch.setattr("app.services.agent_runtime._make_session", make_session)

    original_prompt = agent_runtime._system_prompt

    def build_graph(validated, agent, tools, **kwargs):
        capture.graph_calls.append((validated, agent, tools, kwargs))
        capture.prompts.append(
            original_prompt(
                agent.system_prompt,
                validated,
                kwargs.get("output_format"),
                kwargs.get("unavailable"),
            )
        )
        return FakeGraph(capture)

    monkeypatch.setattr("app.services.agent_runtime.build_graph", build_graph)
