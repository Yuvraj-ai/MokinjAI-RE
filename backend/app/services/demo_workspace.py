"""Provision and reap isolated, five-hour guest workspaces.

The default public walkthrough is recorded: it seeds display-only model metadata,
sanitized completed sessions and executions, and never holds a provider credential.
The older live demo remains available only when DEMO_MODELS is explicitly set.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
from typing import Literal
import uuid
from decimal import Decimal

from fastapi import HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.crypto import encrypt_api_key
from app.database import async_session
from app.logging import logger
from app.models.agent import Agent, AgentDocument, AgentSkill, AgentSubagent, AgentTool
from app.models.api_key import ApiKey, ApiKeyAgent
from app.models.chat import ChatMessage, ChatSession
from app.models.chat_file import ChatFile
from app.models.execution import Execution
from app.models.knowledge import DOCUMENT_STATUS_STORED, Document
from app.models.llm_profile import LlmProfile
from app.models.llm_provider import LlmProviderConnection
from app.models.prompt import PromptTemplate
from app.models.session import Session
from app.models.skill import Skill
from app.models.storage_purge import StoragePurge
from app.models.structured_output import StructuredOutput
from app.models.tool import Tool
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.llm_profile import ProviderName
from app.schemas.structured_output import OutputField
from app.services.agent_capabilities import DEFAULT_MAX_OUTPUT_TOKENS, capabilities_for
from app.services.model_catalog import CatalogEntry, langchain_card, load_openrouter
from app.services.reasoning_levels import OPENROUTER_LEVELS
from app.services.sessions import add_session, hash_secret, new_refresh_token
from app.services.storage import build_storage_key, get_storage

DEMO_DURATION = timedelta(hours=5)
SAMPLE_DIRECTORY = Path(__file__).with_name("demo_samples")
SAMPLE_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

# Status values used for display-only recorded model rows. They are deliberately
# not "verified": a recorded demo has no credential and cannot run live inference.
RECORDED_STATUS = "recorded"


class DemoModel(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    provider: ProviderName
    model_id: str = Field(min_length=1, max_length=255)
    api_key: str = Field(min_length=1)
    base_url: str | None = None
    context_window: int = Field(default=128_000, ge=8192)
    max_output_tokens: int | None = Field(default=None, gt=0)
    input_modalities: list[Literal["text", "image"]] = Field(default_factory=lambda: ["text"])
    input_price_per_million: float = Field(default=0, ge=0)
    output_price_per_million: float = Field(default=0, ge=0)


_demo_model_list = TypeAdapter(list[DemoModel])


@dataclass(frozen=True)
class ModelSpec:
    name: str
    provider: ProviderName
    model_id: str
    api_key: str | None
    base_url: str | None
    explicit: frozenset[str]
    context_window: int = 128_000
    max_output_tokens: int | None = None
    input_modalities: tuple[str, ...] = ("text",)
    input_price_per_million: float = 0
    output_price_per_million: float = 0
    reasoning_levels: tuple[dict, ...] | None = None


@dataclass(frozen=True)
class ProfileMetadata:
    name: str
    provider: str
    model_id: str
    context_window: int
    max_output_tokens: int | None
    input_modalities: list[str]
    input_price_per_million: float
    output_price_per_million: float
    cache_price_per_million: float
    reasoning_levels: list[dict] | None
    metadata_sources: dict[str, str | bool] | None


@dataclass(frozen=True)
class SampleFile:
    filename: str
    mime_type: str
    payload: bytes


@dataclass
class StarterRows:
    prompts: list[PromptTemplate]
    outputs: list[StructuredOutput]
    skills: list[Skill]
    tools: list[Tool]
    research_agent: Agent
    analyst_agent: Agent
    quick_answers_agent: Agent | None


# Display-only models for the recorded walkthrough. Metadata is fixed here so
# entry never fetches a catalogue or needs a provider credential.
RECORDED_RESEARCH = ModelSpec(
    name="Research model",
    provider="openrouter",
    model_id="google/gemma-4-31b-it:free",
    api_key=None,
    base_url=None,
    explicit=frozenset({"context_window", "max_output_tokens", "input_modalities", "input_price_per_million", "output_price_per_million"}),
    context_window=262_144,
    max_output_tokens=32_768,
    input_modalities=("text", "image"),
    reasoning_levels=tuple(dict(level) for level in OPENROUTER_LEVELS),
)
RECORDED_ANALYST = ModelSpec(
    name="Document model",
    provider="openrouter",
    model_id="particle-ai/particle-1:free",
    api_key=None,
    base_url=None,
    explicit=frozenset({"context_window", "max_output_tokens", "input_modalities", "input_price_per_million", "output_price_per_million"}),
    context_window=1_048_576,
    max_output_tokens=943_718,
    input_modalities=("text", "image"),
    reasoning_levels=tuple(dict(level) for level in OPENROUTER_LEVELS),
)

# Ordinary Python data for the recorded Playground examples. The activity
# objects use the same shape the runtime streams and the thread renders.
RECORDED_TASKS = (
    {
        "scenario": "compare-sales",
        "agent": "research",
        "title": "Compare April and May sales",
        "user": (
            "Compare April and May sales using the sample spreadsheets. "
            "Which month grew, and what should I highlight?"
        ),
        "reasoning": (
            "The spreadsheets hold the revenue by month, so I should stage both workbooks, "
            "delegate the comparison to Document Analyst, and report the change with its evidence."
        ),
        "assistant": (
            "**May grew over April.** Using the two sample workbooks:\n\n"
            "- **April Metrics.xlsx** — April revenue is the lower starting point.\n"
            "- **May Metrics.xlsx** — May revenue is higher, so the month-over-month trend is positive.\n\n"
            "Highlight the May increase and check the breakdown by product for missing values before "
            "presenting the summary. Document Analyst compared the matching sheets in both files."
        ),
        "files": ["April Metrics.xlsx", "May Metrics.xlsx"],
        "activity": [
            {"type": "files_staged", "names": ["April Metrics.xlsx", "May Metrics.xlsx"]},
            {
                "type": "tool_start",
                "id": "recorded-delegate",
                "name": "Document Analyst",
                "kind": "subagent",
                "args": {"task": "Compare April and May revenue in the sample spreadsheets."},
            },
            {
                "type": "tool_end",
                "id": "recorded-delegate",
                "name": "Document Analyst",
                "kind": "subagent",
                "result": "Compared the April and May Metrics.xlsx sheets; May revenue is higher. Flagged the missing rows.",
                "duration_ms": 2400,
            },
            {"type": "answer_confirmed", "duration_ms": 5200},
        ],
        "duration_ms": 5200,
    },
    {
        "scenario": "operations-summary",
        "agent": "analyst",
        "title": "Summarize the operations notes",
        "user": "Summarize the April and May operations notes. What changed between the months?",
        "reasoning": (
            "Both operations notes are attached, so I can open them, compare the sections, "
            "and cite the filename for each change."
        ),
        "assistant": (
            "The operations notes describe a handover between the two months:\n\n"
            "- **April Operations Notes.docx** records the earlier process and open actions.\n"
            "- **May Operations Notes.docx** shows the updated follow-up items and the same owners.\n\n"
            "The main change is the follow-up status: items that were open in April are assigned and "
            "tracked in May. See the matching sections in each document."
        ),
        "files": ["April Operations Notes.docx", "May Operations Notes.docx"],
        "activity": [
            {"type": "files_staged", "names": ["April Operations Notes.docx", "May Operations Notes.docx"]},
            {
                "type": "tool_start",
                "id": "recorded-read-april",
                "name": "read_file",
                "kind": "tool",
                "args": {"path": "/app/data/April Operations Notes.docx"},
            },
            {
                "type": "tool_end",
                "id": "recorded-read-april",
                "name": "read_file",
                "kind": "tool",
                "result": "Read the April operations notes and open action items.",
                "duration_ms": 320,
            },
            {
                "type": "tool_start",
                "id": "recorded-read-may",
                "name": "read_file",
                "kind": "tool",
                "args": {"path": "/app/data/May Operations Notes.docx"},
            },
            {
                "type": "tool_end",
                "id": "recorded-read-may",
                "name": "read_file",
                "kind": "tool",
                "result": "Read the May operations notes and updated follow-up status.",
                "duration_ms": 280,
            },
            {"type": "answer_confirmed", "duration_ms": 3100},
        ],
        "duration_ms": 3100,
    },
)


def live_demo_enabled() -> bool:
    """Explicit DEMO_MODELS switches the old live demo on; empty means recorded."""
    return bool(get_settings().DEMO_MODELS.get_secret_value().strip())


def demo_models() -> list[DemoModel]:
    settings = get_settings()
    raw = settings.DEMO_MODELS.get_secret_value()
    if not settings.DEMO_ENABLED:
        reason = "DEMO_ENABLED is false"
    elif settings.SANDBOX_BACKEND not in {"docker", "instabox"}:
        reason = "SANDBOX_BACKEND must be docker or instabox"
    elif not raw.strip():
        reason = "DEMO_MODELS is empty"
    else:
        try:
            models = json.loads(raw)
        except ValueError:
            reason = "DEMO_MODELS is not valid JSON"
        else:
            if not isinstance(models, list) or len(models) != 2:
                reason = "DEMO_MODELS must be a JSON array with exactly two entries"
            else:
                try:
                    return _demo_model_list.validate_python(models)
                except ValidationError as error:
                    index, *path = error.errors(include_input=False)[0]["loc"]
                    field = ".".join(map(str, path)) or "model object"
                    reason = f"DEMO_MODELS entry {index + 1} has an invalid {field}"
    logger.warning("Demo entry blocked: %s", reason)
    raise HTTPException(503, "The public demo is currently unavailable.")


def extra_demo_model() -> DemoModel | None:
    raw = get_settings().DEMO_EXTRA_MODEL.get_secret_value()
    if not raw.strip():
        return None
    try:
        model = DemoModel.model_validate_json(raw)
    except ValidationError:
        logger.warning("DEMO_EXTRA_MODEL must contain one valid model object")
        return None
    if model.provider == "custom" and not model.base_url:
        logger.warning("DEMO_EXTRA_MODEL requires a base URL for a custom provider")
        return None
    return model


def _spec_from_model(model: DemoModel) -> ModelSpec:
    return ModelSpec(
        name=model.name,
        provider=model.provider,
        model_id=model.model_id,
        api_key=model.api_key,
        base_url=model.base_url,
        explicit=frozenset(model.model_fields_set),
        context_window=model.context_window,
        max_output_tokens=model.max_output_tokens,
        input_modalities=tuple(model.input_modalities),
        input_price_per_million=model.input_price_per_million,
        output_price_per_million=model.output_price_per_million,
    )


def profile_metadata(spec: ModelSpec, entry: CatalogEntry | None) -> ProfileMetadata:
    """Resolve model metadata once: explicit settings win over catalogue/card values."""
    source = "openrouter" if entry and spec.provider == "openrouter" else "langchain"
    explicit = spec.explicit
    window = spec.context_window
    output = spec.max_output_tokens
    inputs = list(spec.input_modalities)
    input_price = spec.input_price_per_million
    output_price = spec.output_price_per_million
    cache_price = 0.0
    levels = [dict(level) for level in spec.reasoning_levels] if spec.reasoning_levels is not None else None
    sources: dict[str, str | bool] = {}
    if "context_window" not in explicit and not (entry and entry.context_window):
        sources["default_window"] = True
    if entry:
        if "context_window" not in explicit and entry.context_window:
            window = entry.context_window
            sources["limits"] = source
        if "max_output_tokens" not in explicit and entry.max_output_tokens:
            output = entry.max_output_tokens
            sources.setdefault("limits", source)
        if "input_modalities" not in explicit and entry.image_input is not None:
            inputs = ["text", "image"] if entry.image_input else ["text"]
            sources["inputs"] = source
        if source == "openrouter":
            if (
                not {"input_price_per_million", "output_price_per_million"} & explicit
                and any(
                    price is not None
                    for price in (entry.input_price, entry.output_price, entry.cache_read_price)
                )
            ):
                input_price = entry.input_price or 0.0
                output_price = entry.output_price or 0.0
                cache_price = entry.cache_read_price or 0.0
                sources["prices"] = source
            if entry.reasoning:
                if levels is None:
                    levels = [dict(level) for level in OPENROUTER_LEVELS]
                    sources["reasoning"] = source
    return ProfileMetadata(
        name=spec.name,
        provider=spec.provider,
        model_id=spec.model_id,
        context_window=window,
        max_output_tokens=min(output, window) if output else None,
        input_modalities=inputs,
        input_price_per_million=input_price,
        output_price_per_million=output_price,
        cache_price_per_million=cache_price,
        reasoning_levels=levels,
        metadata_sources=sources or None,
    )


def read_sample_files() -> list[SampleFile]:
    """Read the bundled sample documents. Pure preparation, safe before the admission lock."""
    samples = []
    for sample in sorted(SAMPLE_DIRECTORY.iterdir()):
        samples.append(
            SampleFile(sample.name, SAMPLE_TYPES[sample.suffix], sample.read_bytes())
        )
    return samples


def _field(name: str, description: str, kind="string", **options) -> dict:
    return OutputField(name=name, description=description, type=kind, **options).to_storage()


def _resolve_profile_metadata(
    specs: list[ModelSpec], catalog: dict[str, CatalogEntry], *, recorded: bool
) -> list[ProfileMetadata]:
    resolved = []
    for spec in specs:
        if recorded:
            resolved.append(profile_metadata(spec, None))
        else:
            entry = catalog.get(spec.model_id) if spec.provider == "openrouter" else None
            entry = entry or langchain_card(spec.provider, spec.model_id)
            resolved.append(profile_metadata(spec, entry))
    return resolved


def _profile_rows(
    specs: list[ModelSpec], metadatas: list[ProfileMetadata], *, recorded: bool
):
    connections: list[LlmProviderConnection] = []
    profiles: list[LlmProfile] = []
    for spec, metadata in zip(specs, metadatas, strict=True):
        status = RECORDED_STATUS if recorded else "verified"
        connection = LlmProviderConnection(
            name=spec.name,
            provider=spec.provider,
            base_url=spec.base_url,
            encrypted_api_key=encrypt_api_key(spec.api_key) if spec.api_key else b"",
            status=status,
        )
        profile = LlmProfile(
            name=metadata.name,
            provider=spec.provider,
            model_id=metadata.model_id,
            connection=connection,
            context_window=metadata.context_window,
            compaction_at_tokens=metadata.context_window * 3 // 4,
            max_output_tokens=metadata.max_output_tokens,
            input_price_per_million=metadata.input_price_per_million,
            output_price_per_million=metadata.output_price_per_million,
            cache_price_per_million=metadata.cache_price_per_million,
            input_modalities=metadata.input_modalities,
            reasoning_levels=metadata.reasoning_levels,
            metadata_sources=metadata.metadata_sources,
            status=status,
        )
        connections.append(connection)
        profiles.append(profile)
    return connections, profiles


async def add_examples_and_agents(
    db: AsyncSession,
    workspace: Workspace,
    user: User,
    research_profile: LlmProfile,
    analyst_profile: LlmProfile,
    chat_profile: LlmProfile | None = None,
) -> StarterRows:
    """Add the named starter library and its two agents (and optional Quick Answers)."""
    workspace_id = workspace.id
    prompts = {
        "research": PromptTemplate(
            workspace_id=workspace_id,
            name="Research Brief",
            description="Research a question and delegate document checks.",
            content=(
                "You are a research analyst. Lead with a direct answer, then give the evidence, gaps, "
                "and next steps. Cite the sources you actually use. For questions about the example "
                "files, delegate evidence gathering to Document Analyst when useful. Use available web "
                "search for current information. If there is no source, say so."
            ),
        ),
        "analyst": PromptTemplate(
            workspace_id=workspace_id,
            name="Document Analyst",
            description="Compare sample documents and produce downloadable deliverables.",
            content=(
                "You are a document analyst. Inspect the available sample files before making claims "
                "about them. Cite the filename and page, section, or sheet. Compare like with like "
                "and explain missing values. If asked for a report or spreadsheet, create the "
                "downloadable file with the available file tools and verify its contents."
            ),
        ),
    }
    outputs = {
        "research": StructuredOutput(
            workspace_id=workspace_id,
            name="ResearchBrief",
            description="A concise research brief.",
            fields=[
                _field("summary", "The answer in a few sentences."),
                _field("sources", "Sources consulted.", "list", items_type="string"),
            ],
        ),
        "analyst": StructuredOutput(
            workspace_id=workspace_id,
            name="DocumentReview",
            description="Evidence from a file review.",
            fields=[
                _field("finding", "The main finding."),
                _field("evidence", "Reference to the supporting file, page, section, or sheet."),
            ],
        ),
    }
    skills = {
        "research": Skill(
            workspace_id=workspace_id,
            name="Evidence_Check",
            description="Check that important claims are supported by evidence.",
            content="# Evidence check\nTie each key claim to a source. List open questions separately.",
        ),
        "analyst": Skill(
            workspace_id=workspace_id,
            name="Review_Workbook",
            description="Verify spreadsheet totals and flag missing values.",
            content="# Workbook review\nCheck column units, totals, and missing cells. Use /Percentage_Change when needed.",
        ),
    }
    tools = {
        "analyst": Tool(
            workspace_id=workspace_id,
            name="Percentage_Change",
            code='def Percentage_Change(before: float, after: float) -> str:\n'
            '    """Calculate the percentage change between two values.\n\n'
            '    Args:\n'
            '        before: The starting value.\n'
            '        after: The ending value.\n'
            '    """\n'
            '    if before == 0:\n'
            '        return "Percentage change is undefined when the starting value is zero."\n'
            '    return str(round((after - before) / before * 100, 2)) + "%"\n',
        ),
    }
    db.add_all([*prompts.values(), *outputs.values(), *skills.values(), *tools.values()])
    await db.flush()

    research_caps = capabilities_for(
        research_profile.provider,
        research_profile.model_id,
        max_output_tokens_override=research_profile.max_output_tokens,
    )
    analyst_caps = capabilities_for(
        analyst_profile.provider,
        analyst_profile.model_id,
        max_output_tokens_override=analyst_profile.max_output_tokens,
    )

    def _agent_params(caps, profile: LlmProfile) -> dict:
        return {
            "max_tokens": min(DEFAULT_MAX_OUTPUT_TOKENS, caps.max_output_tokens),
            "streaming": True,
        }

    def _files(profile: LlmProfile) -> dict:
        return {
            "document_upload": True,
            "document_output": True,
            "media_upload": [value for value in profile.input_modalities if value == "image"],
        }

    research_agent = Agent(
        workspace_id=workspace_id,
        name="Research Brief",
        description=prompts["research"].description,
        source_prompt_id=prompts["research"].id,
        system_prompt=prompts["research"].content,
        llm_profile_id=research_profile.id,
        structured_output_id=outputs["research"].id if research_caps.structured_output else None,
        web_search=(
            {"enabled": True, "method": "native"}
            if research_caps.native_web_search
            else None
        ),
        files=_files(research_profile),
        params=_agent_params(research_caps, research_profile),
        created_by=user.id,
    )
    analyst_agent = Agent(
        workspace_id=workspace_id,
        name="Document Analyst",
        description=prompts["analyst"].description,
        source_prompt_id=prompts["analyst"].id,
        system_prompt=prompts["analyst"].content,
        llm_profile_id=analyst_profile.id,
        structured_output_id=outputs["analyst"].id if analyst_caps.structured_output else None,
        web_search=(
            {"enabled": True, "method": "native"}
            if analyst_caps.native_web_search
            else None
        ),
        files=_files(analyst_profile),
        params=_agent_params(analyst_caps, analyst_profile),
        created_by=user.id,
    )
    db.add_all([research_agent, analyst_agent])
    await db.flush()

    quick_answers = None
    if chat_profile is not None:
        params = {
            "streaming": True,
            "max_tokens": min(1024, chat_profile.max_output_tokens or 1024),
        }
        # anymodel's Nemotron needs this server-side switch to stay in question-answer mode.
        if (
            chat_profile.provider == "custom"
            and chat_profile.model_id == "am/nemotron-3-ultra-550b-a55b"
        ):
            chat_profile.reasoning_levels = [{"level": "off", "api_value": None}]
            params["reasoning"] = "off"
        quick_answers = Agent(
            workspace_id=workspace_id,
            name="Quick Answers",
            description="Short, direct answers to everyday questions.",
            system_prompt=(
                "Answer the user's question directly and concisely. Lead with the answer. "
                "Add a brief explanation only when it helps. If you are unsure, say so."
            ),
            llm_profile_id=chat_profile.id,
            params=params,
            created_by=user.id,
        )
        db.add(quick_answers)
        await db.flush()

    db.add_all(
        [
            AgentSkill(agent_id=research_agent.id, skill_id=skills["research"].id),
            AgentSkill(agent_id=analyst_agent.id, skill_id=skills["analyst"].id),
            AgentTool(agent_id=analyst_agent.id, tool_id=tools["analyst"].id),
            AgentSubagent(agent_id=research_agent.id, subagent_id=analyst_agent.id),
        ]
    )
    await db.flush()
    return StarterRows(
        prompts=list(prompts.values()),
        outputs=list(outputs.values()),
        skills=list(skills.values()),
        tools=list(tools.values()),
        research_agent=research_agent,
        analyst_agent=analyst_agent,
        quick_answers_agent=quick_answers,
    )


def prepare_sample_documents(
    workspace_id: str, samples: list[SampleFile]
) -> tuple[list[Document], list[tuple[str, bytes, str]]]:
    """Build the document rows and their storage keys before any upload begins."""
    storage = get_storage()
    documents: list[Document] = []
    uploads: list[tuple[str, bytes, str]] = []
    for sample in samples:
        document_id = str(uuid.uuid4())
        key = build_storage_key(workspace_id, document_id)
        documents.append(
            Document(
                id=document_id,
                workspace_id=workspace_id,
                filename=sample.filename,
                file_url=key,
                file_size=len(sample.payload),
                mime_type=sample.mime_type,
                status=DOCUMENT_STATUS_STORED,
                metadata_={"original_filename": sample.filename, "storage_backend": storage.name},
            )
        )
        uploads.append((key, sample.payload, sample.mime_type))
    return documents, uploads


async def add_recorded_runs(
    db: AsyncSession,
    workspace: Workspace,
    user: User,
    starters: StarterRows,
    research_profile: LlmProfile,
    analyst_profile: LlmProfile,
) -> None:
    """Seed sanitized completed sessions/executions for the recorded Playground tasks."""
    agents = {"research": starters.research_agent, "analyst": starters.analyst_agent}
    profiles = {"research": research_profile, "analyst": analyst_profile}
    now = datetime.now(timezone.utc)
    for index, task in enumerate(RECORDED_TASKS):
        agent = agents[task["agent"]]
        profile = profiles[task["agent"]]
        started = now - timedelta(minutes=20 * (len(RECORDED_TASKS) - index))
        completed = started + timedelta(milliseconds=task["duration_ms"])
        usage = {
            "input_tokens": 1280 + index * 140,
            "output_tokens": 320 + index * 60,
            "total_tokens": 1600 + index * 200,
        }
        execution = Execution(
            workspace_id=workspace.id,
            agent_id=agent.id,
            status="completed",
            trigger_type="chat",
            input_data={
                "recorded": True,
                "scenario": task["scenario"],
                "content": task["user"],
            },
            output_data={"content": task["assistant"]},
            provider=profile.provider,
            model_id=profile.model_id,
            token_usage=usage,
            execution_time_ms=task["duration_ms"],
            ttft_ms=min(1200, task["duration_ms"] // 3),
            started_at=started,
            completed_at=completed,
            created_at=started,
        )
        db.add(execution)
        await db.flush()
        chat_session = ChatSession(
            workspace_id=workspace.id,
            agent_id=agent.id,
            title=task["title"],
            created_by=user.id,
            created_at=started,
            updated_at=completed,
        )
        db.add(chat_session)
        await db.flush()
        db.add_all(
            [
                ChatMessage(
                    session_id=chat_session.id,
                    role="user",
                    content=task["user"],
                    created_at=started,
                ),
                ChatMessage(
                    session_id=chat_session.id,
                    role="assistant",
                    content=task["assistant"],
                    reasoning=task["reasoning"],
                    activity=task["activity"],
                    status="completed",
                    usage=usage,
                    output_format="markdown",
                    execution_id=execution.id,
                    created_at=completed,
                ),
            ]
        )
    await db.flush()


async def create_admin_example_key(
    db: AsyncSession, workspace: Workspace, user: User, research_agent: Agent
) -> ApiKey:
    key = ApiKey(
        workspace_id=workspace.id,
        name="Example integration",
        prefix="mkj_example",
        key_hash=hash_secret(new_refresh_token()),
        description="A disabled example showing integration settings.",
        disabled_at=datetime.now(timezone.utc),
        expires_at=user.demo_expires_at,
        created_by=user.id,
        credit_limit_usd=Decimal("5"),
        credit_reset_period="monthly",
        all_agents=False,
    )
    db.add(key)
    await db.flush()
    db.add(ApiKeyAgent(api_key_id=key.id, agent_id=research_agent.id))
    await db.flush()
    return key


def _admission_settings() -> None:
    settings = get_settings()
    if not settings.DEMO_ENABLED:
        logger.warning("Demo entry blocked: %s", "DEMO_ENABLED is false")
        raise HTTPException(503, "The public demo is currently unavailable.")
    if settings.SANDBOX_BACKEND not in {"docker", "instabox"}:
        logger.warning("Demo entry blocked: %s", "SANDBOX_BACKEND must be docker or instabox")
        raise HTTPException(503, "The public demo is currently unavailable.")


async def _cleanup_demo_uploads(
    workspace_id: str,
    keys: list[str],
    *,
    verify_committed: bool,
    bind=None,
) -> None:
    """Queue StoragePurge rows for keys whose database rows did not commit.

    A lost commit acknowledgement is verified on a fresh connection before
    anything is deleted. If the database cannot be reached, the workspace id is
    logged so the storage keys can be reconciled later.
    """
    if not keys:
        return
    try:
        factory = (
            async_sessionmaker(bind, class_=AsyncSession, expire_on_commit=False)
            if bind is not None
            else async_session
        )
        async with factory() as fresh:
            if verify_committed:
                committed = await fresh.scalar(
                    select(Document.id).where(Document.workspace_id == workspace_id).limit(1)
                )
                if committed is not None:
                    logger.warning(
                        "Demo entry commit was acknowledged as failed but workspace %s is committed; keeping files",
                        workspace_id,
                    )
                    return
            fresh.add_all([StoragePurge(storage_key=key) for key in dict.fromkeys(keys)])
            await fresh.commit()
    except Exception:
        logger.exception(
            "Demo entry cleanup could not record storage purges for workspace %s; reconcile these keys: %s",
            workspace_id,
            ", ".join(dict.fromkeys(keys)),
        )


async def provision_demo(
    db: AsyncSession,
    ip_address: str | None,
    *,
    refresh_token: str | None = None,
    user_agent: str | None = None,
) -> tuple[User, Session]:
    _admission_settings()
    recorded = not live_demo_enabled()
    if recorded:
        specs = [RECORDED_RESEARCH, RECORDED_ANALYST]
        chat_spec: ModelSpec | None = None
        catalog: dict[str, CatalogEntry] = {}
    else:
        models = demo_models()
        extra = extra_demo_model()
        if extra is not None:
            models.append(extra)
        specs = [_spec_from_model(model) for model in models]
        chat_spec = specs[2] if len(specs) > 2 else None
        catalog = (
            await load_openrouter()
            if any(spec.provider == "openrouter" for spec in specs)
            else {}
        )

    # All pure preparation happens before acquiring the global admission lock.
    metadatas = _resolve_profile_metadata(specs, catalog, recorded=recorded)
    samples = read_sample_files()

    lock_started = time.monotonic()
    workspace_id: str | None = None
    attempted_keys: list[str] = []
    uploads_started = False
    commit_attempted = False
    upload_ms = 0
    try:
        now = datetime.now(timezone.utc)
        # Serialize admission across workers so anonymous callers can't reserve the same capacity.
        await db.execute(text("select pg_advisory_xact_lock(hashtext('mokinjay.demo.admission'))"))
        lock_wait_ms = int((time.monotonic() - lock_started) * 1000)
        active = User.demo_expires_at > now
        active_count = await db.scalar(select(func.count()).select_from(User).where(active))
        ip_count = await db.scalar(
            select(func.count()).select_from(User).join(Session).where(active, Session.ip_address == ip_address)
        )
        if active_count >= 30 or ip_count >= 5:
            raise HTTPException(429, "Demo capacity is full. Please try again later.")

        user = User(
            email=f"guest-{uuid.uuid4().hex}@demo.example.com",
            name="Demo guest",
            hashed_password="!",
            demo_expires_at=now + DEMO_DURATION,
        )
        db.add(user)
        await db.flush()
        workspace = Workspace(name="Demo Workspace", owner_id=user.id)
        db.add(workspace)
        await db.flush()
        workspace_id = workspace.id
        db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="editor"))

        connections, profiles = _profile_rows(specs, metadatas, recorded=recorded)
        for connection, profile in zip(connections, profiles, strict=True):
            connection.workspace_id = workspace.id
            profile.workspace_id = workspace.id
        db.add_all(connections)
        db.add_all(profiles)
        await db.flush()
        research_profile, analyst_profile = profiles[0], profiles[1]
        chat_profile = profiles[2] if len(profiles) > 2 else None

        starters = await add_examples_and_agents(
            db, workspace, user, research_profile, analyst_profile, chat_profile
        )
        await db.flush()
        documents, uploads = prepare_sample_documents(workspace.id, samples)
        db.add_all(documents)
        await db.flush()
        db.add_all(
            [
                AgentDocument(agent_id=starters.analyst_agent.id, document_id=document.id)
                for document in documents
            ]
        )
        if recorded:
            await add_recorded_runs(
                db, workspace, user, starters, research_profile, analyst_profile
            )
        await create_admin_example_key(db, workspace, user, starters.research_agent)

        locked_ids = [
            *starters.prompts,
            *starters.outputs,
            *starters.skills,
            *starters.tools,
            *connections,
            *profiles,
        ]
        user.demo_locked_ids = [row.id for row in locked_ids]

        session = await add_session(
            db,
            user_id=user.id,
            refresh_token=refresh_token or new_refresh_token(),
            user_agent=user_agent,
            ip_address=ip_address,
            expires_at=user.demo_expires_at,
        )
        attempted_keys = [key for key, _, _ in uploads]
        uploads_started = bool(attempted_keys)
        upload_started_clock = time.monotonic()
        if uploads:
            storage = get_storage()
            results = await asyncio.gather(
                *(storage.upload_file(key, data, content_type=mime) for key, data, mime in uploads),
                return_exceptions=True,
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result
        upload_ms = int((time.monotonic() - upload_started_clock) * 1000)
        commit_attempted = True
        await db.commit()
        logger.info(
            "Demo entry committed: mode=%s lock_wait_ms=%d upload_ms=%d",
            "recorded" if recorded else "live",
            lock_wait_ms,
            upload_ms,
        )
        return user, session
    except BaseException:
        bind = db.bind
        try:
            await db.rollback()
        except Exception:
            logger.exception("Demo entry rollback failed for workspace %s", workspace_id)
        if uploads_started and workspace_id is not None:
            await _cleanup_demo_uploads(
                workspace_id,
                attempted_keys,
                verify_committed=commit_attempted,
                bind=bind,
            )
        raise


async def reap_expired_demos(db: AsyncSession) -> None:
    ids = (
        await db.scalars(
            select(User.id)
            .where(User.demo_expires_at <= datetime.now(timezone.utc))
            .order_by(User.demo_expires_at)
            .limit(30)
            .with_for_update(skip_locked=True)
        )
    ).all()
    if not ids:
        return
    workspace_ids = select(Workspace.id).where(Workspace.owner_id.in_(ids))
    library_keys = await db.scalars(select(Document.file_url).where(Document.workspace_id.in_(workspace_ids)))
    chat_keys = await db.execute(
        select(ChatFile.storage_key, ChatFile.model_storage_key).where(ChatFile.workspace_id.in_(workspace_ids))
    )
    keys = set(library_keys) | {key for pair in chat_keys for key in pair if key}
    db.add_all([StoragePurge(storage_key=key) for key in keys if key])
    documents = select(Document.id).where(Document.workspace_id.in_(workspace_ids))
    await db.execute(delete(AgentDocument).where(AgentDocument.document_id.in_(documents)))
    await db.execute(delete(Document).where(Document.workspace_id.in_(workspace_ids)))
    await db.execute(delete(LlmProfile).where(LlmProfile.workspace_id.in_(workspace_ids)))
    await db.execute(delete(Workspace).where(Workspace.owner_id.in_(ids)))
    await db.execute(delete(User).where(User.id.in_(ids)))
    await db.commit()
