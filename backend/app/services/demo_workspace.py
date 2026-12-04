"""Provision and reap isolated, five-hour guest workspaces."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Literal
import uuid
from decimal import Decimal

from fastapi import HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.crypto import encrypt_api_key
from app.logging import logger
from app.models.agent import Agent, AgentDocument, AgentSkill, AgentSubagent, AgentTool
from app.models.api_key import ApiKey, ApiKeyAgent
from app.models.chat_file import ChatFile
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
from app.services.reasoning_levels import ANYMODEL_NEMOTRON_ID, OPENROUTER_LEVELS
from app.services.sessions import hash_secret, new_refresh_token
from app.services.storage import build_storage_key, get_storage

DEMO_DURATION = timedelta(hours=5)
SAMPLE_DIRECTORY = Path(__file__).with_name("demo_samples")
SAMPLE_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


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


def _field(name: str, description: str, kind="string", **options) -> dict:
    return OutputField(name=name, description=description, type=kind, **options).to_storage()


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


async def _seed(
    db: AsyncSession, workspace: Workspace, user: User, models: list[DemoModel],
    catalog: dict[str, CatalogEntry],
) -> list[tuple[str, bytes, str]]:
    workspace_id = workspace.id
    profiles = []
    connections = []
    for model in models:
        entry = catalog.get(model.model_id) if model.provider == "openrouter" else None
        source = "openrouter" if entry else "langchain"
        entry = entry or langchain_card(model.provider, model.model_id)
        explicit = model.model_fields_set
        window = model.context_window
        output = model.max_output_tokens
        inputs = model.input_modalities
        input_price = model.input_price_per_million
        output_price = model.output_price_per_million
        cache_price = 0.0
        levels = None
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
                    and any(price is not None for price in (entry.input_price, entry.output_price, entry.cache_read_price))
                ):
                    input_price = entry.input_price or 0.0
                    output_price = entry.output_price or 0.0
                    cache_price = entry.cache_read_price or 0.0
                    sources["prices"] = source
                if entry.reasoning:
                    levels = [dict(level) for level in OPENROUTER_LEVELS]
                    sources["reasoning"] = source

        connection = LlmProviderConnection(
            workspace_id=workspace_id, name=model.name, provider=model.provider,
            base_url=model.base_url, encrypted_api_key=encrypt_api_key(model.api_key), status="verified",
        )
        db.add(connection)
        connections.append(connection)
        profiles.append(LlmProfile(
            workspace_id=workspace_id, name=model.model_id, provider=model.provider,
            model_id=model.model_id, connection=connection, context_window=window,
            compaction_at_tokens=window * 3 // 4,
            max_output_tokens=min(output, window) if output else None,
            input_price_per_million=input_price,
            output_price_per_million=output_price, cache_price_per_million=cache_price,
            input_modalities=inputs, reasoning_levels=levels, metadata_sources=sources or None,
            status="verified",
        ))
    db.add_all(profiles)

    prompts = [
        PromptTemplate(
            workspace_id=workspace_id, name="Research Brief",
            description="Research a question and delegate document checks.",
            content=(
                "You are a research analyst. Lead with a direct answer, then give the evidence, gaps, "
                "and next steps. Cite the sources you actually use. For questions about the example "
                "files, delegate evidence gathering to Document Analyst when useful. Use available web "
                "search for current information. If there is no source, say so."
            ),
        ),
        PromptTemplate(
            workspace_id=workspace_id, name="Document Analyst",
            description="Compare sample documents and produce downloadable deliverables.",
            content=(
                "You are a document analyst. Inspect the available sample files before making claims "
                "about them. Cite the filename and page, section, or sheet. Compare like with like "
                "and explain missing values. If asked for a report or spreadsheet, create the "
                "downloadable file with the available file tools and verify its contents."
            ),
        ),
    ]
    outputs = [
        StructuredOutput(
            workspace_id=workspace_id, name="ResearchBrief", description="A concise research brief.",
            fields=[
                _field("summary", "The answer in a few sentences."),
                _field("sources", "Sources consulted.", "list", items_type="string"),
            ],
        ),
        StructuredOutput(
            workspace_id=workspace_id, name="DocumentReview", description="Evidence from a file review.",
            fields=[
                _field("finding", "The main finding."),
                _field("evidence", "Reference to the supporting file, page, section, or sheet."),
            ],
        ),
    ]
    skills = [
        Skill(workspace_id=workspace_id, name="Evidence_Check",
              description="Check that important claims are supported by evidence.",
              content="# Evidence check\nTie each key claim to a source. List open questions separately."),
        Skill(workspace_id=workspace_id, name="Review_Workbook",
              description="Verify spreadsheet totals and flag missing values.",
              content="# Workbook review\nCheck column units, totals, and missing cells. Use /Percentage_Change when needed."),
    ]
    tool = Tool(
        workspace_id=workspace_id, name="Percentage_Change",
        code='def Percentage_Change(before: float, after: float) -> str:\n'
             '    """Calculate the percentage change between two values.\n\n'
             '    Args:\n'
             '        before: The starting value.\n'
             '        after: The ending value.\n'
             '    """\n'
             '    if before == 0:\n'
             '        return "Percentage change is undefined when the starting value is zero."\n'
             '    return str(round((after - before) / before * 100, 2)) + "%"\n',
    )
    db.add_all([*prompts, *outputs, *skills, tool])
    await db.flush()

    agents = []
    for index, (prompt, output, profile) in enumerate(zip(prompts, outputs, profiles[:len(prompts)], strict=True)):
        capabilities = capabilities_for(
            profile.provider, profile.model_id, max_output_tokens_override=profile.max_output_tokens,
        )
        agents.append(Agent(
            workspace_id=workspace_id, name=prompt.name, description=prompt.description,
            source_prompt_id=prompt.id, system_prompt=prompt.content, llm_profile_id=profile.id,
            structured_output_id=output.id if capabilities.structured_output else None,
            web_search={"enabled": True, "method": "native"} if index == 0 and capabilities.native_web_search else None,
            files={"document_upload": True, "document_output": True,
                   "media_upload": [value for value in profile.input_modalities if value == "image"]},
            params={"max_tokens": min(DEFAULT_MAX_OUTPUT_TOKENS, capabilities.max_output_tokens),
                    "streaming": True}, created_by=user.id,
        ))
    db.add_all(agents)
    if len(profiles) > len(agents):
        chat_profile = profiles[-1]
        params = {"streaming": True, "max_tokens": min(1024, chat_profile.max_output_tokens or 1024)}
        if chat_profile.provider == "custom" and chat_profile.model_id == ANYMODEL_NEMOTRON_ID:
            chat_profile.reasoning_levels = [{"level": "off", "api_value": None}]
            params["reasoning"] = "off"
        db.add(Agent(
            workspace_id=workspace_id, name="Quick Answers",
            description="Short, direct answers to everyday questions.",
            system_prompt=(
                "Answer the user's question directly and concisely. Lead with the answer. "
                "Add a brief explanation only when it helps. If you are unsure, say so."
            ),
            llm_profile_id=chat_profile.id, params=params, created_by=user.id,
        ))
    await db.flush()
    lead, analyst = agents
    db.add_all([
        AgentSkill(agent_id=lead.id, skill_id=skills[0].id),
        AgentSkill(agent_id=analyst.id, skill_id=skills[1].id),
        AgentTool(agent_id=analyst.id, tool_id=tool.id),
        AgentSubagent(agent_id=lead.id, subagent_id=analyst.id),
    ])
    key = ApiKey(
        workspace_id=workspace_id, name="Example integration", prefix="mkj_example",
        key_hash=hash_secret(new_refresh_token()), description="A disabled example showing integration settings.",
        disabled_at=datetime.now(timezone.utc), expires_at=user.demo_expires_at, created_by=user.id,
        credit_limit_usd=Decimal("5"), credit_reset_period="monthly", all_agents=False,
    )
    db.add(key)
    await db.flush()
    db.add(ApiKeyAgent(api_key_id=key.id, agent_id=lead.id))

    storage = get_storage()
    documents = []
    uploads: list[tuple[str, bytes, str]] = []
    for sample in sorted(SAMPLE_DIRECTORY.iterdir()):
        mime = SAMPLE_TYPES[sample.suffix]
        payload = sample.read_bytes()
        document_id = str(uuid.uuid4())
        key = build_storage_key(workspace_id, document_id)
        documents.append(Document(
            id=document_id, workspace_id=workspace_id, filename=sample.name, file_url=key,
            file_size=len(payload), mime_type=mime, status=DOCUMENT_STATUS_STORED,
            metadata_={"original_filename": sample.name, "storage_backend": storage.name},
        ))
        uploads.append((key, payload, mime))
    db.add_all(documents)
    await db.flush()
    db.add_all([AgentDocument(agent_id=analyst.id, document_id=doc.id) for doc in documents])
    user.demo_locked_ids = [row.id for row in [*prompts, *outputs, *skills, tool, *connections, *profiles]]
    await db.flush()
    return uploads


async def provision_demo(db: AsyncSession, ip_address: str | None) -> User:
    models = demo_models()
    extra = extra_demo_model()
    if extra is not None:
        models.append(extra)
    catalog = await load_openrouter() if any(model.provider == "openrouter" for model in models) else {}
    now = datetime.now(timezone.utc)
    # Serialize admission across workers so anonymous callers can't reserve the same capacity.
    await db.execute(text("select pg_advisory_xact_lock(hashtext('mokinjay.demo.admission'))"))
    active = User.demo_expires_at > now
    active_count = await db.scalar(select(func.count()).select_from(User).where(active))
    ip_count = await db.scalar(
        select(func.count()).select_from(User).join(Session).where(active, Session.ip_address == ip_address)
    )
    if active_count >= 30 or ip_count >= 5:
        raise HTTPException(429, "Demo capacity is full. Please try again later.")

    user = User(
        email=f"guest-{uuid.uuid4().hex}@demo.example.com", name="Demo guest",
        hashed_password="!", demo_expires_at=now + DEMO_DURATION,
    )
    db.add(user)
    await db.flush()
    workspace = Workspace(name="Demo Workspace", owner_id=user.id)
    db.add(workspace)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="editor"))
    uploads = await _seed(db, workspace, user, models, catalog)

    storage = get_storage()
    results = await asyncio.gather(
        *(storage.upload_file(key, data, content_type=mime) for key, data, mime in uploads),
        return_exceptions=True,
    )
    if any(isinstance(result, BaseException) for result in results):
        await db.rollback()
        db.add_all([StoragePurge(storage_key=key) for key, _, _ in uploads])
        await db.commit()
        raise HTTPException(503, "The demo sample files could not be prepared. Please try again.")
    return user


async def reap_expired_demos(db: AsyncSession) -> None:
    ids = (
        await db.scalars(
            select(User.id).where(User.demo_expires_at <= datetime.now(timezone.utc))
            .order_by(User.demo_expires_at).limit(30).with_for_update(skip_locked=True)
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
