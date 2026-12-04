from fastapi import APIRouter, Depends, Response
from cryptography.fernet import InvalidToken
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.crypto import decrypt_api_key, encrypt_api_key
from app.database import get_db
from app.logging import logger
from app.middleware.auth import get_current_user
from app.middleware.rbac import require_workspace_role
from app.models.agent import Agent
from app.models.llm_profile import LlmProfile
from app.models.llm_provider import LlmProviderConnection
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.routers.llm_profiles import _resolve_window
from app.schemas.llm_provider import (
    ConnectionResult,
    ModelResult,
    ProviderListResponse,
    ProviderModelResponse,
    ProviderResponse,
    ProviderSyncResponse,
    ProviderTestRequest,
    ProviderTestResponse,
)
from app.services.model_catalog import CatalogEntry, load_openrouter
from app.services.model_inputs import normalise_input_modalities
from app.services.model_discovery import DEFAULT_CONTEXT_WINDOW, DiscoveredModel, discover
from app.services.provider_models import ListResult, list_provider_models
from app.services.llm_probe import ConnectionCheck, ModelProbe, check_connection, probe_models
from app.services.model_profiles import default_compaction_tokens, lookup_max_input_tokens
from app.services.reasoning_levels import (
    OPENROUTER_LEVELS,
    ReasoningLevelsError,
    normalise_reasoning_levels,
)
from app.utils.errors import BadRequestException, ConflictException, NotFoundException

router = APIRouter()

HOSTED = ("openai", "anthropic", "gemini")
_GROUPS = ("limits", "prices", "inputs", "reasoning")


def _model_response(model: LlmProfile) -> ProviderModelResponse:
    return ProviderModelResponse(
        id=model.id,
        model_id=model.model_id,
        name=model.name,
        provider=model.provider,
        context_window=model.context_window,
        compaction_at_tokens=model.compaction_at_tokens,
        max_output_tokens=model.max_output_tokens,
        input_price_per_million=model.input_price_per_million,
        output_price_per_million=model.output_price_per_million,
        cache_price_per_million=model.cache_price_per_million,
        status=model.status,
        last_error=model.last_error,
        usable=model.status == "verified",
        sources={k: v for k, v in (model.metadata_sources or {}).items() if k in _GROUPS},
        default_window=bool((model.metadata_sources or {}).get("default_window")),
        input_modalities=normalise_input_modalities(model.input_modalities),
        inputs_unconfirmed=model.provider in HOSTED
        and bool((model.metadata_sources or {}).get("inputs_unconfirmed")),
        reasoning_levels=model.reasoning_levels,
    )


MAX_CUSTOM_MODELS = 50
NO_MODELS_CHANGED = "The provider returned no models for this key; nothing was changed"


def _to_response(conn: LlmProviderConnection) -> ProviderResponse:
    models = sorted(conn.models, key=lambda m: (m.name.lower(), m.model_id))
    return ProviderResponse(
        id=conn.id,
        workspace_id=conn.workspace_id,
        name=conn.name,
        provider=conn.provider,
        base_url=conn.base_url,
        has_api_key=bool(conn.encrypted_api_key),
        status=conn.status,
        last_error=conn.last_error,
        created_at=conn.created_at,
        updated_at=conn.updated_at,
        models=[_model_response(m) for m in models],
    )


async def _load_connection(
    db: AsyncSession, workspace_id: str, provider_id: str
) -> LlmProviderConnection:
    result = await db.execute(
        select(LlmProviderConnection)
        .options(selectinload(LlmProviderConnection.models))
        .where(
            LlmProviderConnection.id == provider_id,
            LlmProviderConnection.workspace_id == workspace_id,
        )
        .execution_options(populate_existing=True)
    )
    conn = result.scalar_one_or_none()
    if conn is None:
        raise NotFoundException("Provider")
    return conn


async def _agents_using(db: AsyncSession, workspace_id: str, model_ids: list[str]) -> dict[str, list[str]]:
    """Map model row id -> sorted names of agents that use it."""
    if not model_ids:
        return {}
    rows = (
        await db.execute(
            select(Agent.llm_profile_id, Agent.name).where(
                Agent.workspace_id == workspace_id,
                Agent.llm_profile_id.in_(model_ids),
            )
        )
    ).all()
    used: dict[str, list[str]] = {}
    for model_row_id, agent_name in rows:
        used.setdefault(model_row_id, []).append(agent_name)
    return {k: sorted(v) for k, v in used.items()}


def _probe_failure_field(provider: str, error: str | None) -> str:
    text = error or ""
    if text.startswith("HTTP 401") or text.startswith("HTTP 403") or "API key" in text:
        return "api_key"
    if "base URL" in text:
        return "base_url"
    if text.startswith(("Connection failed", "Request timed out")) and provider == "custom":
        return "base_url"
    return "connection"


def _not_saved(connection: ConnectionResult, request: ProviderTestRequest, reason: str | None = None):
    return ProviderTestResponse(
        saved=False,
        connection=connection,
        models=[
            ModelResult(
                index=i,
                id=m.id,
                model_id=m.model_id,
                ok=False,
                error=reason or "Not tested because the connection failed",
            )
            for i, m in enumerate(request.models)
        ],
    )


async def _run_test(
    db: AsyncSession,
    workspace_id: str,
    request: ProviderTestRequest,
    existing: LlmProviderConnection | None,
) -> ProviderTestResponse:
    base_url = request.base_url.strip() if request.base_url and request.base_url.strip() else None
    if request.provider == "custom" and not base_url:
        raise BadRequestException("Custom providers require a base URL")
    if existing is not None and request.provider != existing.provider:
        raise BadRequestException("The provider cannot be changed")
    hosted = request.provider in HOSTED
    if not hosted and not request.models:
        raise BadRequestException("Add at least one model")
    if not hosted and len(request.models) > MAX_CUSTOM_MODELS:
        raise BadRequestException(f"A custom connection can have at most {MAX_CUSTOM_MODELS} models")

    submitted_row_ids = [m.id for m in request.models if m.id]
    if len(submitted_row_ids) != len(set(submitted_row_ids)):
        raise BadRequestException("Each model can appear only once")

    for m in request.models:
        if "reasoning_levels" not in m.model_fields_set:
            continue
        try:
            m.reasoning_levels = normalise_reasoning_levels(m.reasoning_levels)
        except ReasoningLevelsError as exc:
            raise BadRequestException(f"{m.model_id}: {exc}") from None

    openrouter_filled: list[dict[str, str]] = []
    if request.provider == "openrouter":
        if base_url:
            raise BadRequestException("OpenRouter connections have no base URL")
        stored_ids = {m.id: m.model_id for m in existing.models} if existing is not None else {}
        openrouter_filled = await _fill_from_openrouter(request.models, stored_ids)

    resolved: list[tuple[int, int]] = []
    seen: set[str] = set()
    for m in request.models:
        if m.model_id in seen:
            raise BadRequestException(f"Model {m.model_id} is listed twice")
        seen.add(m.model_id)
        if hosted:
            # The user's value stands; LangChain only fills a blank.
            window = (
                m.context_window
                or lookup_max_input_tokens(request.provider, m.model_id)
                or DEFAULT_CONTEXT_WINDOW
            )
        else:
            window = _resolve_window(request.provider, m.model_id, m.context_window)
        compaction = m.compaction_at_tokens or default_compaction_tokens(window)
        if compaction > window:
            raise BadRequestException("Compaction threshold cannot exceed the context window")
        if m.max_output_tokens is not None and m.max_output_tokens > window:
            raise BadRequestException("Max output tokens cannot exceed the context window")
        resolved.append((window, compaction))

    api_key = request.api_key.strip()
    if not api_key:
        if existing is None:
            raise BadRequestException("API key is required")
        try:
            api_key = decrypt_api_key(existing.encrypted_api_key)
        except (InvalidToken, ValueError, TypeError):
            raise BadRequestException(
                "The stored API key cannot be read; enter the key again"
            ) from None

    # A hosted update that leaves `models` out keeps the stored models; only [] removes them.
    keep_models = hosted and existing is not None and "models" not in request.model_fields_set
    existing_models: dict[str, LlmProfile] = {}
    if existing is not None:
        existing_models = {m.id: m for m in existing.models}
        for m in request.models:
            if m.id is not None and m.id not in existing_models:
                raise BadRequestException("A model does not belong to this provider")
        submitted_ids = {m.id for m in request.models if m.id}
        removed = (
            []
            if keep_models
            else [mid for mid in existing_models if mid not in submitted_ids]
        )
        used = await _agents_using(db, workspace_id, removed)
        if used:
            detail = "; ".join(
                f"{existing_models[mid].name} (used by {', '.join(names)})"
                for mid, names in used.items()
            )
            raise ConflictException(f"Cannot remove models that agents use: {detail}")

    if hosted:
        return await _run_hosted(
            db, workspace_id, request, existing, existing_models, resolved, api_key, keep_models
        )

    # Probes run before any write; the session holds no write transaction yet.
    check: ConnectionCheck = await check_connection(
        provider=request.provider, api_key=api_key, base_url=base_url
    )
    if check.outcome == "failed":
        return _not_saved(
            ConnectionResult(ok=False, field=check.field or "connection", error=check.error),
            request,
        )

    if request.provider == "openrouter":
        # Every ID was found in OpenRouter's catalogue above; no completion is sent.
        probes: list[ModelProbe] = [ModelProbe(m.model_id, True, None, False) for m in request.models]
    else:
        probes = await probe_models(
            provider=request.provider,
            api_key=api_key,
            base_url=base_url,
            model_ids=[m.model_id for m in request.models],
        )
    any_ok = any(p.ok for p in probes)

    if check.outcome == "inconclusive" and not any_ok:
        blocking = next((p for p in probes if p.auth_or_connection), None)
        if blocking is not None:
            return _not_saved(
                ConnectionResult(
                    ok=False,
                    field=_probe_failure_field(request.provider, blocking.error),
                    error=blocking.error,
                ),
                request,
            )

    results = [
        ModelResult(index=i, id=m.id, model_id=m.model_id, ok=p.ok, error=p.error)
        for i, (m, p) in enumerate(zip(request.models, probes))
    ]
    connection_result = ConnectionResult(ok=True)
    if not all(p.ok for p in probes) and not request.save_anyway:
        return ProviderTestResponse(saved=False, connection=connection_result, models=results)

    conn_status = "verified" if (check.outcome == "ok" or any_ok) else "unconfirmed"
    conn_error = None if conn_status == "verified" else (
        "The provider could not confirm the connection and every model failed"
    )

    ciphertext = encrypt_api_key(api_key)
    conn = existing or LlmProviderConnection(workspace_id=workspace_id)
    conn.name = request.name
    conn.provider = request.provider
    conn.base_url = base_url
    conn.encrypted_api_key = ciphertext
    conn.status = conn_status
    conn.last_error = conn_error
    db.add(conn)

    submitted_ids = {m.id for m in request.models if m.id}
    for mid, model in existing_models.items():
        if mid not in submitted_ids:
            await db.delete(model)
    if existing_models:
        await db.flush()

    for index, (m, (window, compaction), probe) in enumerate(zip(request.models, resolved, probes)):
        row = existing_models.get(m.id) if m.id else None
        if request.provider == "openrouter":
            kept = _unchanged_sources(row, m, window) if row is not None else {}
            kept.update(openrouter_filled[index])
            pending_sources = kept or None
            # A saved row with its ID unchanged keeps its status; only Sync retires or revives it.
            kept_status = (
                (row.status, row.last_error)
                if row is not None and row.model_id == m.model_id
                else None
            )
        if row is None:
            row = LlmProfile(workspace_id=workspace_id)
            row.connection = conn
        row.name = m.name
        row.provider = request.provider
        row.model_id = m.model_id
        row.base_url = None
        row.encrypted_api_key = None
        row.context_window = window
        row.compaction_at_tokens = compaction
        row.max_output_tokens = m.max_output_tokens
        row.input_price_per_million = m.input_price_per_million
        row.output_price_per_million = m.output_price_per_million
        row.cache_price_per_million = m.cache_price_per_million
        if "input_modalities" in m.model_fields_set:
            row.input_modalities = normalise_input_modalities(m.input_modalities)
        if "reasoning_levels" in m.model_fields_set or row.id is None:
            row.reasoning_levels = m.reasoning_levels
        if request.provider == "openrouter":
            row.metadata_sources = pending_sources
        row.status = "verified" if probe.ok else "failed"
        row.last_error = None if probe.ok else probe.error
        if request.provider == "openrouter" and kept_status is not None:
            row.status, row.last_error = kept_status
        db.add(row)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictException("Two models in this connection have the same model ID") from None
    saved = await _load_connection(db, workspace_id, conn.id)
    logger.info(f"LLM provider {saved.id} saved with status {conn_status}")
    return ProviderTestResponse(
        saved=True,
        connection=connection_result,
        models=results,
        provider=_to_response(saved),
    )


def _sources_blob(
    sources: dict[str, str], default_window: bool, inputs_unconfirmed: bool = False
) -> dict | None:
    blob: dict = dict(sources)
    if default_window:
        blob["default_window"] = True
    if inputs_unconfirmed:
        blob["inputs_unconfirmed"] = True
    return blob or None


def _resolve_inputs(m: ModelInput, row: LlmProfile | None) -> tuple[list[str], str | None, bool]:
    """(modalities, inputs source, unconfirmed) for a submitted hosted row.

    The server decides what is a user edit; a client can never claim a source or the flag.
    """
    stored = (row.metadata_sources or {}) if row is not None else {}
    if row is not None and "input_modalities" not in m.model_fields_set:
        # An older client never clobbers a stored value.
        return (
            normalise_input_modalities(row.input_modalities),
            stored.get("inputs"),
            bool(stored.get("inputs_unconfirmed")),
        )
    modalities = normalise_input_modalities(m.input_modalities)
    if row is None or modalities != normalise_input_modalities(row.input_modalities):
        # A new row or a changed value is a user edit: user-owned, no source, not flagged.
        return modalities, None, False
    return modalities, stored.get("inputs"), bool(stored.get("inputs_unconfirmed"))


async def _openrouter_catalog() -> dict[str, CatalogEntry]:
    try:
        catalog = await load_openrouter()
    except Exception:  # noqa: BLE001 - reported below as unavailable
        catalog = {}
    if not catalog:
        raise BadRequestException("OpenRouter's model list is unavailable right now; try again shortly")
    return catalog


def _openrouter_checked(m: ModelInput, stored_ids: dict[str, str]) -> bool:
    """New rows and rows whose model ID changed are checked against the catalogue. A saved
    row with its ID unchanged keeps its stored status (Sync is what retires or revives it)."""
    return m.id is None or stored_ids.get(m.id) != m.model_id


async def _fill_from_openrouter(
    models: list[ModelInput], stored_ids: dict[str, str]
) -> list[dict[str, str]]:
    """Refuse new IDs OpenRouter does not list; fill empty values from its catalogue.

    Returns, per row, the value groups that were filled (source `openrouter`). A value the
    user supplied stands and carries no source.
    """
    catalog = await _openrouter_catalog()
    filled: list[dict[str, str]] = []
    for m in models:
        entry = catalog.get(m.model_id)
        if entry is None:
            if not _openrouter_checked(m, stored_ids):
                filled.append({})
                continue
            raise BadRequestException(f"OpenRouter does not list the model {m.model_id}")
        groups: dict[str, str] = {}
        if m.context_window is None and m.max_output_tokens is None:
            m.context_window = entry.context_window or DEFAULT_CONTEXT_WINDOW
            m.default_window = entry.context_window is None
            output = entry.max_output_tokens
            m.max_output_tokens = output if output and output <= m.context_window else None
            groups["limits"] = "openrouter"
        if not (m.input_price_per_million or m.output_price_per_million or m.cache_price_per_million):
            m.input_price_per_million = entry.input_price or 0.0
            m.output_price_per_million = entry.output_price or 0.0
            m.cache_price_per_million = entry.cache_read_price or 0.0
            if any(v is not None for v in (entry.input_price, entry.output_price, entry.cache_read_price)):
                groups["prices"] = "openrouter"
        if m.id is None and entry.image_input is not None and m.input_modalities == ["text"]:
            m.input_modalities = normalise_input_modalities(["image"] if entry.image_input else [])
            groups["inputs"] = "openrouter"
        if m.id is None and m.reasoning_levels is None and entry.reasoning:
            m.reasoning_levels = [dict(row) for row in OPENROUTER_LEVELS]
            groups["reasoning"] = "openrouter"
        filled.append(groups)
    return filled


def _unchanged_sources(row: LlmProfile, m: ModelInput, window: int) -> dict[str, str]:
    """Stored sources whose values the submission left as they were."""
    stored = dict(row.metadata_sources or {})
    same = {
        "limits": window == row.context_window and m.max_output_tokens == row.max_output_tokens,
        "prices": (m.input_price_per_million, m.output_price_per_million, m.cache_price_per_million)
        == (row.input_price_per_million, row.output_price_per_million, row.cache_price_per_million),
        "inputs": normalise_input_modalities(m.input_modalities)
        == normalise_input_modalities(row.input_modalities),
        "reasoning": "reasoning_levels" not in m.model_fields_set
        or m.reasoning_levels == row.reasoning_levels,
    }
    return {g: v for g, v in stored.items() if g in same and same[g]}


def _resolve_levels(m: ModelInput, row: LlmProfile | None) -> tuple[list | None, str | None]:
    """(levels, reasoning source) for a submitted hosted row; same user-edit rule as inputs."""
    stored = (row.metadata_sources or {}) if row is not None else {}
    if row is not None and "reasoning_levels" not in m.model_fields_set:
        return row.reasoning_levels, stored.get("reasoning")
    if row is None or m.reasoning_levels != row.reasoning_levels:
        return m.reasoning_levels, None
    return row.reasoning_levels, stored.get("reasoning")


async def _discover_models(provider: str, api_key: str) -> tuple[ListResult, list[DiscoveredModel]]:
    listed = await list_provider_models(provider=provider, api_key=api_key)
    if not listed.ok:
        return listed, []
    try:
        catalog = await load_openrouter()
    except Exception:  # noqa: BLE001 - the catalogue never blocks a save
        catalog = {}
    return listed, discover(provider, listed.models, catalog)


def _apply_discovered(row: LlmProfile, found: DiscoveredModel) -> None:
    row.name = found.name
    row.context_window = found.context_window
    row.compaction_at_tokens = default_compaction_tokens(found.context_window)
    row.max_output_tokens = found.max_output_tokens
    row.input_price_per_million = found.input_price or 0.0
    row.output_price_per_million = found.output_price or 0.0
    row.cache_price_per_million = found.cache_read_price or 0.0
    row.metadata_sources = _sources_blob(found.sources, found.default_window, found.inputs_unconfirmed)
    row.input_modalities = found.input_modalities
    row.reasoning_levels = found.reasoning_levels


async def _run_hosted(
    db: AsyncSession,
    workspace_id: str,
    request: ProviderTestRequest,
    existing: LlmProviderConnection | None,
    existing_models: dict[str, LlmProfile],
    resolved: list[tuple[int, int]],
    api_key: str,
    keep_models: bool = False,
) -> ProviderTestResponse:
    """OpenAI, Anthropic and Gemini: the key's model list replaces completion probes."""
    listed, found = await _discover_models(request.provider, api_key)
    if not listed.ok:
        return _not_saved(
            ConnectionResult(ok=False, field=listed.field or "connection", error=listed.error),
            request,
            reason="Not saved because the connection failed",
        )
    if not found:
        if existing is not None:
            raise BadRequestException(NO_MODELS_CHANGED)
        return _not_saved(
            ConnectionResult(ok=False, field="api_key", error="This key has no chat models available"),
            request,
            reason="Not saved because the connection failed",
        )
    listed_ids = {m.model_id for m in listed.models}

    conn = existing or LlmProviderConnection(workspace_id=workspace_id)
    conn.name = request.name
    conn.provider = request.provider
    conn.base_url = None
    conn.encrypted_api_key = encrypt_api_key(api_key)
    conn.status = "verified"
    conn.last_error = None
    db.add(conn)

    defaulted: list[str] = []
    if existing is None:
        for d in found:
            row = LlmProfile(workspace_id=workspace_id)
            row.connection = conn
            row.provider = request.provider
            row.model_id = d.model_id
            row.status = "verified"
            row.last_error = None
            _apply_discovered(row, d)
            db.add(row)
            if d.default_window:
                defaulted.append(d.model_id)
    else:
        submitted_ids = {m.id for m in request.models if m.id}
        for mid, model in existing_models.items():
            if keep_models:
                if model.model_id in listed_ids:
                    model.status, model.last_error = "verified", None
                else:
                    model.status, model.last_error = "retired", "The provider no longer lists this model"
            elif mid not in submitted_ids:
                await db.delete(model)
        if existing_models and not keep_models:
            await db.flush()
        for m, (window, compaction) in zip([] if keep_models else request.models, resolved):
            window_defaulted = m.default_window or (
                not m.context_window and window == DEFAULT_CONTEXT_WINDOW
                and not lookup_max_input_tokens(request.provider, m.model_id)
            )
            row = existing_models.get(m.id) if m.id else None
            stored_row = row
            if row is None:
                row = LlmProfile(workspace_id=workspace_id)
                row.connection = conn
            row.name = m.name
            row.provider = request.provider
            row.model_id = m.model_id
            row.base_url = None
            row.encrypted_api_key = None
            row.context_window = window
            row.compaction_at_tokens = compaction
            row.max_output_tokens = m.max_output_tokens
            row.input_price_per_million = m.input_price_per_million
            row.output_price_per_million = m.output_price_per_million
            row.cache_price_per_million = m.cache_price_per_million
            modalities, inputs_source, unconfirmed = _resolve_inputs(m, stored_row)
            levels, levels_source = _resolve_levels(m, stored_row)
            row_sources = {k: v for k, v in m.sources.items() if k not in ("inputs", "reasoning")}
            if inputs_source:
                row_sources["inputs"] = inputs_source
            if levels_source:
                row_sources["reasoning"] = levels_source
            row.input_modalities = modalities
            row.reasoning_levels = levels
            row.metadata_sources = _sources_blob(row_sources, window_defaulted, unconfirmed)
            if m.model_id in listed_ids:
                row.status, row.last_error = "verified", None
            else:
                row.status, row.last_error = "retired", "The provider no longer lists this model"
            db.add(row)
            if window_defaulted:
                defaulted.append(m.model_id)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictException("Two models in this connection have the same model ID") from None
    saved = await _load_connection(db, workspace_id, conn.id)
    logger.info(f"LLM provider {saved.id} saved with {len(saved.models)} models")
    response = _to_response(saved)
    return ProviderTestResponse(
        saved=True,
        connection=ConnectionResult(ok=True),
        models=[
            ModelResult(
                index=i, id=m.id, model_id=m.model_id, ok=m.status == "verified", error=m.last_error
            )
            for i, m in enumerate(response.models)
        ],
        provider=response,
        defaulted=defaulted,
        inputs_unconfirmed=[m.model_id for m in response.models if m.inputs_unconfirmed],
    )


@router.get("", response_model=ProviderListResponse)
async def list_providers(
    workspace_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    total = (
        await db.execute(
            select(func.count())
            .select_from(LlmProviderConnection)
            .where(LlmProviderConnection.workspace_id == workspace_id)
        )
    ).scalar_one()
    rows = (
        await db.execute(
            select(LlmProviderConnection)
            .options(selectinload(LlmProviderConnection.models))
            .where(LlmProviderConnection.workspace_id == workspace_id)
            .order_by(LlmProviderConnection.created_at.desc(), LlmProviderConnection.id)
        )
    ).scalars().all()
    return ProviderListResponse(providers=[_to_response(r) for r in rows], total=total)


def _restrict_demo_provider(user: User, request: ProviderTestRequest) -> None:
    if user.demo_expires_at is not None and (request.base_url or request.provider == "custom"):
        raise BadRequestException("Demo mode supports hosted providers with their default URLs.")


@router.post("/test", response_model=ProviderTestResponse)
async def test_new_provider(
    workspace_id: str,
    request: ProviderTestRequest,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _restrict_demo_provider(current_user, request)
    logger.info(f"Testing LLM provider '{request.name}' for user {current_user.id}")
    return await _run_test(db, workspace_id, request, None)


@router.post("/{provider_id}/test", response_model=ProviderTestResponse)
async def test_existing_provider(
    workspace_id: str,
    provider_id: str,
    request: ProviderTestRequest,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _restrict_demo_provider(current_user, request)
    existing = await _load_connection(db, workspace_id, provider_id)
    logger.info(f"Retesting LLM provider {provider_id} for user {current_user.id}")
    return await _run_test(db, workspace_id, request, existing)


def _refresh_row(row: LlmProfile, d: DiscoveredModel) -> None:
    """Refresh only the groups whose stored source is set; a missing key means the user owns it."""
    stored = dict(row.metadata_sources or {})
    changed = False
    # A group with no source key is refreshed only while every value is still at its empty default.
    limits_empty = (
        "limits" not in stored
        and bool(stored.get("default_window"))
        and row.context_window == DEFAULT_CONTEXT_WINDOW
        and row.max_output_tokens is None
    )
    if "limits" in stored or limits_empty or (stored.get("default_window") and not d.default_window):
        if not d.default_window:
            old_default = default_compaction_tokens(row.context_window)
            row.context_window = d.context_window
            row.compaction_at_tokens = (
                default_compaction_tokens(d.context_window)
                if row.compaction_at_tokens == old_default
                else min(row.compaction_at_tokens, d.context_window)
            )
            row.max_output_tokens = d.max_output_tokens
            stored.pop("default_window", None)
            if "limits" in d.sources:
                stored["limits"] = d.sources["limits"]
            changed = True
        elif "limits" in d.sources:
            row.max_output_tokens = d.max_output_tokens
            stored["limits"] = d.sources["limits"]
            changed = True
    prices_empty = (
        "prices" not in stored
        and not row.input_price_per_million
        and not row.output_price_per_million
        and not row.cache_price_per_million
    )
    if ("prices" in stored or prices_empty) and "prices" in d.sources:
        row.input_price_per_million = d.input_price or 0.0
        row.output_price_per_million = d.output_price or 0.0
        row.cache_price_per_million = d.cache_read_price or 0.0
        stored["prices"] = d.sources["prices"]
        changed = True
    # Inputs: only a row that is not user-owned (it holds an inputs source or the unconfirmed
    # flag) and only when discovery answered. A user-edited row has neither key.
    if ("inputs" in stored or stored.get("inputs_unconfirmed")) and "inputs" in d.sources:
        row.input_modalities = d.input_modalities
        stored["inputs"] = d.sources["inputs"]
        stored.pop("inputs_unconfirmed", None)
        changed = True
    # Reasoning levels: rows still holding the source, or never set (NULL) ones.
    if ("reasoning" in stored or row.reasoning_levels is None) and d.reasoning_levels:
        row.reasoning_levels = d.reasoning_levels
        stored["reasoning"] = "langchain"
        changed = True
    if changed:
        row.metadata_sources = stored or None


async def _sync_openrouter(db, workspace_id: str, conn: LlmProviderConnection, current_user) -> ProviderSyncResponse:
    """Refresh catalogue-sourced values; retire IDs OpenRouter no longer lists. Never adds or deletes."""
    catalog = await _openrouter_catalog()
    retired = 0
    for row in conn.models:
        entry = catalog.get(row.model_id)
        if entry is None:
            if row.status != "retired":
                retired += 1
            row.status, row.last_error = "retired", "OpenRouter no longer lists this model"
            continue
        row.status, row.last_error = "verified", None
        stored = dict(row.metadata_sources or {})
        if stored.get("limits") == "openrouter" and entry.context_window:
            old_default = default_compaction_tokens(row.context_window)
            row.context_window = entry.context_window
            row.compaction_at_tokens = (
                default_compaction_tokens(entry.context_window)
                if row.compaction_at_tokens == old_default
                else min(row.compaction_at_tokens, entry.context_window)
            )
            output = entry.max_output_tokens
            row.max_output_tokens = output if output and output <= entry.context_window else None
        if stored.get("prices") == "openrouter":
            row.input_price_per_million = entry.input_price or 0.0
            row.output_price_per_million = entry.output_price or 0.0
            row.cache_price_per_million = entry.cache_read_price or 0.0
        if stored.get("inputs") == "openrouter" and entry.image_input is not None:
            row.input_modalities = normalise_input_modalities(["image"] if entry.image_input else [])
        if stored.get("reasoning") == "openrouter":
            row.reasoning_levels = [dict(r) for r in OPENROUTER_LEVELS] if entry.reasoning else None
    conn.status, conn.last_error = "verified", None
    await db.commit()
    saved = await _load_connection(db, workspace_id, conn.id)
    logger.info(f"OpenRouter connection {conn.id} synced by {current_user.id}: {retired} retired")
    return ProviderSyncResponse(**_to_response(saved).model_dump(), added=0, retired=retired)


@router.post("/{provider_id}/sync", response_model=ProviderSyncResponse)
async def sync_provider(
    workspace_id: str,
    provider_id: str,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    conn = await _load_connection(db, workspace_id, provider_id)
    if conn.provider == "openrouter":
        return await _sync_openrouter(db, workspace_id, conn, current_user)
    if conn.provider not in HOSTED:
        raise BadRequestException("Only OpenAI, Anthropic and Gemini connections can be synced")
    try:
        api_key = decrypt_api_key(conn.encrypted_api_key)
    except (InvalidToken, ValueError, TypeError):
        raise BadRequestException("The stored API key cannot be read; enter the key again") from None
    listed, found = await _discover_models(conn.provider, api_key)
    if not listed.ok:
        raise BadRequestException(listed.error or "Could not list the provider's models")
    if not found and conn.models:
        raise BadRequestException(NO_MODELS_CHANGED)

    listed_ids = {m.model_id for m in listed.models}
    found_by_id = {d.model_id: d for d in found}
    existing = {m.model_id: m for m in conn.models}
    added = retired = 0
    added_ids: set[str] = set()
    for model_id, row in existing.items():
        if model_id not in listed_ids:
            if row.status != "retired":
                retired += 1
            row.status, row.last_error = "retired", "The provider no longer lists this model"
            continue
        row.status, row.last_error = "verified", None
        if model_id in found_by_id:
            _refresh_row(row, found_by_id[model_id])
    for d in found:
        if d.model_id in existing or d.model_id in added_ids:
            continue
        added_ids.add(d.model_id)
        row = LlmProfile(workspace_id=workspace_id)
        row.connection = conn
        row.provider = conn.provider
        row.model_id = d.model_id
        row.status = "verified"
        _apply_discovered(row, d)
        db.add(row)
        added += 1
    conn.status, conn.last_error = "verified", None
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictException("Two models in this connection have the same model ID") from None
    saved = await _load_connection(db, workspace_id, provider_id)
    logger.info(f"LLM provider {provider_id} synced by {current_user.id}: {added} added, {retired} retired")
    return ProviderSyncResponse(**_to_response(saved).model_dump(), added=added, retired=retired)


@router.delete("/{provider_id}", status_code=204)
async def delete_provider(
    workspace_id: str,
    provider_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    conn = await _load_connection(db, workspace_id, provider_id)
    used = await _agents_using(db, workspace_id, [m.id for m in conn.models])
    if used:
        names = sorted({n for v in used.values() for n in v})
        raise ConflictException("This provider is used by: " + ", ".join(names))
    await db.execute(delete(LlmProfile).where(LlmProfile.provider_connection_id == conn.id))
    await db.execute(delete(LlmProviderConnection).where(LlmProviderConnection.id == conn.id))
    await db.commit()
    return Response(status_code=204)
