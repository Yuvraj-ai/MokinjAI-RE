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

    async def astream_events(self, payload, version, config=None):
        self._capture.payloads.append(payload)
        yield {
            "event": "on_chain_end",
            "name": "LangGraph",
            "parent_ids": [],
            "metadata": {},
            "data": {"output": {"messages": [AIMessage(content="ok")]}},
        }


async def setup_agent(
    db_session,
    workspace,
    *,
    attach: list[str] = (),
    files: dict | None = None,
    profile_fields: dict | None = None,
    label: str = "",
):
    profile = build_model(workspace.id, name=f"Primary{label}", **(profile_fields or {}))
    db_session.add(profile)
    await db_session.flush()
    agent = Agent(
        workspace_id=workspace.id,
        name=f"Filer{label}",
        llm_profile_id=profile.id,
        system_prompt="Be brief.",
        params={},
        files=files,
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

    def make_session(config, validated, data_dir, persist_output=False):
        session = DockerLikeSession(
            data_dir=data_dir,
            persist_output=persist_output,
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
                kwargs.get("file_block"),
            )
        )
        return FakeGraph(capture)

    monkeypatch.setattr("app.services.agent_runtime.build_graph", build_graph)


# -- Task 14b: the real fileops guards behind a fake session ----------------- #

import os  # noqa: E402

from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402

from app.services.sandbox.fileops import RunState, run_op  # noqa: E402
from app.services.sandbox.session import FileOpResult  # noqa: E402
from unit_tests.fakes import ScriptedChatModel  # noqa: E402


class LedgerFakeSession:
    """`execute_fileop` runs the real fileops dispatch over a persist-mode RunState in a temp tree.

    The guard texts a model sees are therefore the real ones. `image` is attached to every
    `read` unless the call asked for `images=False`, like the kernel.
    """

    persist_output = True
    uses_docker = True

    def __init__(self, root, *, image: dict | None = None):
        self.data_dir = os.path.join(root, "data")
        self.output_dir = os.path.join(root, "output")
        self.work_dir = os.path.join(root, "work")
        for path in (self.data_dir, self.output_dir, self.work_dir):
            os.makedirs(path, exist_ok=True)
        self.state = RunState(self.data_dir, self.output_dir, self.work_dir, persist_output=True)
        self.image = image
        self.calls: list[tuple[str, dict]] = []

    def execute_fileop(self, op, args=None, timeout=None):
        args = dict(args or {})
        self.calls.append((op, args))
        payload = run_op(op, args, self.state)
        images = list(payload.get("images") or [])
        if op == "read" and self.image is not None and args.get("images") is not False:
            images = [self.image]
        return FileOpResult(
            ok=bool(payload.get("ok")),
            text=str(payload.get("text", "")),
            images=images,
            delivered=list(payload.get("delivered") or []),
            not_delivered=list(payload.get("not_delivered") or []),
        )


class RecordingScriptedChatModel(ScriptedChatModel):
    """A scripted model that keeps the messages of every call."""

    seen: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.seen.append(list(messages))
        message = self.script.pop(0)
        return ChatResult(generations=[ChatGeneration(message=message)])
