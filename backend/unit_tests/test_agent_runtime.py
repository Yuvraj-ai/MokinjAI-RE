"""The runtime's model and tool building, and the chat stream's execution record.

No provider and no sandbox: the graph is scripted, capability lookup is fixed, and
the sandbox never starts because no tool is invoked.
"""

import json

import pytest
from cryptography.fernet import Fernet
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from app.config import get_settings
from app.crypto import encrypt_api_key
from app.models.agent import Agent
from app.models.execution import Execution
from app.models.knowledge import DOCUMENT_STATUS_STORED, Document, FileFolder
from app.models.llm_profile import LlmProfile
from app.models.skill import Skill
from app.models.tool import Tool
from app.services.agent_composition import AgentInput, validate_agent
from app.services.agent_runtime import (
    AgentRuntimeError,
    _cap,
    _cost,
    build_chat_model,
    build_tools,
    reasoning_kwargs,
)
from app.services.sandbox import InMemoryToolSource, SandboxSession
from unit_tests.factories import build_model

AGENT_CODE = '''def weather(city: str) -> str:
    """Look up the weather.

    Args:
        city: The city to look up.
    """
    return city
'''


@pytest.fixture(autouse=True)
def fixed_model_profile(monkeypatch):
    monkeypatch.setattr(
        "app.services.agent_capabilities.lookup_profile",
        lambda provider, model_id: {"max_output_tokens": 4096},
    )


@pytest.fixture
def encryption_key():
    settings = get_settings()
    previous = getattr(settings, "LLM_ENCRYPTION_KEY", "")
    settings.LLM_ENCRYPTION_KEY = Fernet.generate_key().decode()
    yield settings.LLM_ENCRYPTION_KEY
    settings.LLM_ENCRYPTION_KEY = previous


def make_profile(workspace_id: str) -> LlmProfile:
    return build_model(
        workspace_id, name="Primary", input_price_per_million=2.0,
        output_price_per_million=10.0, cache_price_per_million=0.5,
    )


class TestModelBuilding:
    def test_parameters_are_mapped_per_provider(self, monkeypatch, encryption_key):
        captured = {}

        def fake_init(target, **kwargs):
            captured["target"] = target
            captured["kwargs"] = kwargs
            return object()

        monkeypatch.setattr("app.services.agent_runtime.init_chat_model", fake_init)
        params = {
            "temperature": 0.4,
            "max_tokens": 2048,
            "top_p": 0.9,
            "seed": 3,
            "stop": ["END"],
            "reasoning": "high",
            "streaming": True,
        }

        for provider, token_key, stop_key in (
            ("openai", "max_tokens", "stop"),
            ("anthropic", "max_tokens", "stop_sequences"),
            ("gemini", "max_output_tokens", "stop"),
        ):
            profile = make_profile("w")
            profile.provider = provider
            build_chat_model(profile, params)

            assert captured["target"].endswith(":gpt-4o-mini")
            assert captured["kwargs"][token_key] == 2048
            assert captured["kwargs"][stop_key] == ["END"]
            assert captured["kwargs"]["temperature"] == 0.4
            assert captured["kwargs"]["reasoning_effort"] == "high"
            assert captured["kwargs"]["streaming"] is True

    def test_a_custom_profile_uses_its_base_url(self, monkeypatch, encryption_key):
        captured = {}

        def fake_init(target, **kwargs):
            captured["target"] = target
            captured["kwargs"] = kwargs
            return object()

        monkeypatch.setattr("app.services.agent_runtime.init_chat_model", fake_init)
        profile = make_profile("w")
        profile.provider = "custom"
        profile.connection.base_url = "http://localhost:11434/v1"

        build_chat_model(profile, {})

        assert captured["target"].startswith("deepseek:")
        assert captured["kwargs"]["base_url"] == "http://localhost:11434/v1"

    def test_custom_provider_builds_chat_deepseek_with_base_url(self, encryption_key):
        profile = make_profile("w")
        profile.provider = "custom"
        profile.connection.base_url = "https://gw.example/v1"

        model = build_chat_model(profile, {})

        assert type(model).__name__ == "ChatDeepSeek"
        assert model.api_base == "https://gw.example/v1"

    def test_custom_stream_reads_reasoning_field(self):
        from langchain_deepseek import ChatDeepSeek

        model = ChatDeepSeek(model="m", api_key="k", api_base="https://gw.example/v1")
        chunk = {"choices": [{"delta": {"reasoning": "think"}, "index": 0}]}
        out = model._convert_chunk_to_generation_chunk(chunk, AIMessageChunk, {})
        assert out.message.additional_kwargs["reasoning_content"] == "think"


class TestConnectionCredentials:
    @pytest.mark.asyncio
    async def test_a_run_uses_the_connections_key_and_base_url(
        self, monkeypatch, encryption_key, db_session, test_workspace
    ):
        captured = {}

        def fake_init(target, **kwargs):
            captured["kwargs"] = kwargs
            return object()

        monkeypatch.setattr("app.services.agent_runtime.init_chat_model", fake_init)
        profile = build_model(
            test_workspace.id, provider="custom", model_id="local-1",
            api_key="sk-from-connection", base_url="http://llm.internal/v1",
        )
        db_session.add(profile)
        await db_session.commit()

        validated = await validate_agent(
            db_session,
            test_workspace.id,
            AgentInput(
                name="A", description=None, llm_profile_id=profile.id, system_prompt="Hi",
                source_prompt_id=None, params={}, structured_output_id=None, web_search=None,
                skill_ids=[], tool_ids=[], folders=[], documents=[],
            ),
            agent_id=None,
        )
        build_chat_model(validated.profile, validated.params)

        assert captured["kwargs"]["api_key"] == "sk-from-connection"
        assert captured["kwargs"]["base_url"] == "http://llm.internal/v1"


class TestToolBuilding:
    @pytest.mark.asyncio
    async def test_builtins_and_skills_are_exposed(
        self, db_session, test_workspace
    ):
        profile = make_profile(test_workspace.id)
        tool = Tool(workspace_id=test_workspace.id, name="weather", code=AGENT_CODE)
        skill = Skill(
            workspace_id=test_workspace.id,
            name="Timekeeper",
            description="Knows the time",
            content="Use /current_time.",
        )
        folder = FileFolder(workspace_id=test_workspace.id, name="Handbook")
        db_session.add_all([profile, tool, skill, folder])
        await db_session.commit()
        await db_session.refresh(folder)
        document = Document(
            workspace_id=test_workspace.id,
            folder_id=folder.id,
            filename="handbook.txt",
            file_url="workspaces/x/files/y",
            file_size=10,
            mime_type="text/plain",
            status=DOCUMENT_STATUS_STORED,
        )
        db_session.add(document)
        await db_session.commit()
        await db_session.refresh(document)

        validated = await validate_agent(
            db_session,
            test_workspace.id,
            AgentInput(
                name="A",
                description=None,
                llm_profile_id=profile.id,
                system_prompt="You help.",
                source_prompt_id=None,
                params={},
                structured_output_id=None,
                web_search=None,
                skill_ids=[skill.id],
                tool_ids=[tool.id],
                documents=[document.id],
            ),
            agent_id=None,
        )
        session = SandboxSession(tools=InMemoryToolSource({tool.name: tool.code}))

        tools = await build_tools(
            db_session,
            test_workspace.id,
            validated,
            session,
            depth=0,
            filenames=["handbook.txt"],
        )
        names = [tool["name"] if isinstance(tool, dict) else tool.name for tool in tools]

        assert set(names) == {"weather", "current_time", "read_skill", "execute_python"}

    @pytest.mark.asyncio
    async def test_a_provider_native_search_spec_survives_tool_dedupe(
        self, db_session, test_workspace
    ):
        profile = make_profile(test_workspace.id)
        db_session.add(profile)
        await db_session.commit()
        await db_session.refresh(profile)

        validated = await validate_agent(
            db_session,
            test_workspace.id,
            AgentInput(
                name="Searcher",
                description=None,
                llm_profile_id=profile.id,
                system_prompt="Search when needed.",
                source_prompt_id=None,
                params={},
                structured_output_id=None,
                web_search={"enabled": True, "method": "native"},
                skill_ids=[],
                tool_ids=[],
                folders=[],
                documents=[],
            ),
            agent_id=None,
        )
        session = SandboxSession(tools=InMemoryToolSource({}))

        tools = await build_tools(db_session, test_workspace.id, validated, session, depth=0)

        assert {"type": "web_search"} in tools


class TestCap:
    def test_live_objects_become_json_safe(self):
        output = ToolMessage(content="5", tool_call_id="call_1", name="additions")
        capped = _cap(output)
        assert isinstance(capped, str)
        json.dumps(capped)

    def test_plain_values_keep_their_shape(self):
        assert _cap({"a": 1, "b": [2]}) == {"a": 1, "b": [2]}
        assert _cap("text") == "text"
        assert _cap(None) is None


class TestCost:
    def test_cache_reads_are_priced_separately(self, encryption_key):
        profile = make_profile("w")
        usage = {
            "input_tokens": 1_000_000,
            "output_tokens": 100_000,
            "total_tokens": 1_100_000,
            "cache_read_tokens": 250_000,
        }
        assert _cost(profile, usage) == pytest.approx(2.625)




class TestReasoningValues:
    def _profile(self, provider, levels):
        profile = make_profile("w")
        profile.provider = provider
        profile.connection.base_url = "https://gw.example/v1"
        profile.reasoning_levels = levels
        return profile

    def _capture(self, monkeypatch):
        captured = {}

        def fake_init(target, **kwargs):
            captured.update(kwargs)
            return object()

        monkeypatch.setattr("app.services.agent_runtime.init_chat_model", fake_init)
        return captured

    def test_custom_level_sends_its_api_value(self, monkeypatch, encryption_key):
        captured = self._capture(monkeypatch)
        build_chat_model(self._profile("custom", [{"level": "high", "api_value": "HIGH-X"}]), {"reasoning": "high"})
        assert captured["reasoning_effort"] == "HIGH-X"

    def test_off_with_empty_value_sends_nothing(self, monkeypatch, encryption_key):
        captured = self._capture(monkeypatch)
        build_chat_model(self._profile("custom", [{"level": "off", "api_value": None}]), {"reasoning": "off"})
        assert "reasoning_effort" not in captured and "reasoning" not in captured

    def test_anymodel_nemotron_off_disables_thinking_in_the_request(self, monkeypatch, encryption_key):
        captured = self._capture(monkeypatch)
        profile = self._profile("custom", [{"level": "off", "api_value": None}])
        profile.model_id = "am/nemotron-3-ultra-550b-a55b"
        build_chat_model(profile, {"reasoning": "off"})
        assert captured["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
        assert "reasoning_effort" not in captured

    def test_hosted_row_without_stored_levels_sends_the_level_name(self, monkeypatch, encryption_key):
        captured = self._capture(monkeypatch)
        build_chat_model(self._profile("openai", None), {"reasoning": "medium"})
        assert captured["reasoning_effort"] == "medium"

    def test_openrouter_level_sends_reasoning_effort_dict(self):
        assert reasoning_kwargs("openrouter", "high") == {"reasoning": {"effort": "high"}}
        assert reasoning_kwargs("custom", "high") == {"reasoning_effort": "high"}
        assert reasoning_kwargs("custom", None) == {}


class TestOpenRouterModel:
    def test_openrouter_builds_chat_openrouter_with_mokinjay_title(self, encryption_key):
        profile = make_profile("w")
        profile.provider = "openrouter"
        profile.model_id = "deepseek/deepseek-v4-flash"
        profile.connection.base_url = None
        profile.reasoning_levels = [{"level": "high", "api_value": "high"}]
        model = build_chat_model(profile, {"reasoning": "high", "stop": ["END"], "max_tokens": 100})
        assert type(model).__name__ == "ChatOpenRouter"
        assert model.app_title == "Mokinjay"
        assert model.model_name == "deepseek/deepseek-v4-flash"
        assert model.reasoning == {"effort": "high"}
        assert model.stop == ["END"]
        assert model.max_tokens == 100
