import asyncio
import json
import secrets
from contextlib import suppress
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.crypto import decrypt_api_key, encrypt_api_key
from app.database import async_session, get_db
from app.logging import logger
from app.middleware.demo import DEMO_LOCKED
from app.middleware.auth import get_current_user
from app.middleware.rbac import require_workspace_role
from app.models.connector import ConnectorGrant, ConnectorInstance
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.schemas.connector import (
    CatalogEntryResponse,
    CatalogResponse,
    ConnectorCreate,
    ConnectorUpdate,
    ConnectorListResponse,
    ConnectorResponse,
    MCPCallback,
)
from app.services.connector_catalog import CatalogEntry, get_entry, list_entries
from app.services.connector_runtime import ConnectorProbeError, probe_connector_tools
from app.services.custom_mcp import CustomMCPConfig
from app.services.custom_mcp_oauth import (
    FLOW_SECONDS, ConnectorOAuth, GrantStorage, await_callback, complete_flow, open_flow,
    redirect_uri, revoke_grant, set_flow_state,
)
from app.utils.errors import BadRequestException, ConflictException, ForbiddenException, NotFoundException

router = APIRouter()


def _entry_for(connector_type: str) -> CatalogEntry:
    entry = get_entry(connector_type)
    if entry is None:
        raise BadRequestException(f"Unknown connector type: {connector_type}")
    return entry


def _assert_supported(entry: CatalogEntry, user: User) -> None:
    """OAuth is declared in the catalog and refused on every write path.

    Refusing rather than hiding the entries means the catalog stays a complete
    statement of what exists, and adding OAuth later changes this one predicate.
    """
    if user.demo_expires_at is not None and entry.transport == "stdio":
        raise ForbiddenException(DEMO_LOCKED)
    if entry.auth_type == "oauth":
        raise BadRequestException(
            f"{entry.display_name} signs in with OAuth, which is not supported yet."
        )


def _assert_config_is_complete(entry: CatalogEntry, config: dict) -> None:
    allowed = set(entry.config_fields)
    unknown = sorted(set(config) - allowed)
    if unknown:
        raise BadRequestException(
            f"{entry.display_name} does not accept {', '.join(unknown)} in its configuration."
        )
    for field in entry.config_fields:
        value = config.get(field)
        if not isinstance(value, str) or not value.strip():
            raise BadRequestException(
                f"{entry.display_name} requires '{field}' in its configuration."
            )


def _assert_secret_matches(entry: CatalogEntry, secret: str, *, is_update: bool = False) -> None:
    if entry.auth_type == "none":
        if secret:
            raise BadRequestException(f"{entry.display_name} does not take a secret.")
        return
    if not secret and not is_update:
        raise BadRequestException(f"{entry.secret_label or 'A secret'} is required.")


def _custom_config(request, user_id, instance=None):
    try:
        settings = CustomMCPConfig.model_validate(request.config)
    except ValidationError as exc:
        raise BadRequestException(exc.errors()[0]["msg"]) from None
    config = settings.model_dump()
    previous = dict(instance.config) if instance else {}
    chat_users = set(previous.pop("chat_user_ids", []))
    connection_fields = config.keys() - {"description", "use_in_chats"}
    changed = any(config[field] != previous.get(field) for field in connection_fields)
    if changed and not request.trust_server:
        raise BadRequestException("Confirm you trust this MCP server before continuing.")
    secret = request.auth_secret.strip()
    if len(secret) > 8192 or any(ord(char) < 32 or ord(char) > 126 for char in secret):
        raise BadRequestException("The credential contains unsupported characters or is too long.")
    needs_key = settings.auth_type == "api_key"
    needs_client_secret = (
        settings.auth_type == "oauth" and settings.oauth_client == "manual"
        and settings.client_auth_method != "none"
    )
    accepts_secret = needs_key or needs_client_secret
    if secret and not accepts_secret:
        raise BadRequestException("The selected authentication does not take a secret.")
    identity_fields = (
        "url", "auth_type", "client_id", "issuer_url", "metadata_url", "authorization_url",
        "token_url", "registration_url", "oauth_client", "api_key_header", "client_auth_method",
    )
    keep = instance and accepts_secret and all(
        config[field] == previous.get(field) for field in identity_fields
    )
    encrypted = encrypt_api_key(secret) if secret else instance.auth_encrypted if keep else None
    if accepts_secret and encrypted is None:
        message = "Enter an API key for this server and header." if needs_key else "Enter the registered client secret."
        raise BadRequestException(message)
    if settings.use_in_chats:
        chat_users.add(user_id)
    else:
        chat_users.discard(user_id)
    config["chat_user_ids"] = sorted(chat_users)
    config["use_in_chats"] = False
    return config, encrypted, changed or bool(secret)


def _personal_tools(credential: bytes | None) -> list[str] | None:
    if credential is None:
        return None
    try:
        return json.loads(decrypt_api_key(credential)).get("tools", [])
    except Exception:
        return None


def _to_response(instance: ConnectorInstance, user_id=None, personal_tools=None) -> ConnectorResponse:
    entry = get_entry(instance.connector_type)
    custom = instance.connector_type == "custom_mcp"
    config = dict(instance.config or {})
    if custom:
        config["use_in_chats"] = user_id in config.pop("chat_user_ids", [])
    return ConnectorResponse(
        id=instance.id,
        workspace_id=instance.workspace_id,
        connector_type=instance.connector_type,
        # A catalog entry that has been renamed or removed must not take the list
        # down with it: the row is still returned, labelled with what it claims.
        display_name=entry.display_name if entry else "Custom MCP" if custom else instance.connector_type,
        name=instance.name,
        transport=entry.transport if entry else "streamable_http" if custom else "unknown",
        auth_type=entry.auth_type if entry else config.get("auth_type", "unknown"),
        auth_scope=instance.auth_scope,
        status=instance.status,
        has_auth=instance.auth_encrypted is not None,
        config=config,
        oauth_connected=personal_tools is not None,
        tools=(personal_tools or []) if instance.auth_scope == "user" else list(instance.tool_names or []),
        last_error=instance.last_error,
        last_tested_at=instance.last_tested_at,
        created_at=instance.created_at,
        updated_at=instance.updated_at,
    )


async def _load_rows(db: AsyncSession, workspace_id: str) -> list[ConnectorInstance]:
    result = await db.execute(
        select(ConnectorInstance)
        .where(ConnectorInstance.workspace_id == workspace_id)
        .order_by(ConnectorInstance.created_at.desc())
    )
    return list(result.scalars().all())


def _assert_name_is_free(
    rows: list[ConnectorInstance], name: str, *, exclude_id: str | None
) -> None:
    wanted = name.lower()
    for row in rows:
        if row.id != exclude_id and row.name.lower() == wanted:
            raise ConflictException(f'A connector named "{row.name}" already exists.')


async def _load_instance(
    db: AsyncSession, workspace_id: str, connector_id: str, *, lock=False
) -> ConnectorInstance:
    query = select(ConnectorInstance).where(
        ConnectorInstance.id == connector_id,
        ConnectorInstance.workspace_id == workspace_id,
    )
    result = await db.execute(query.with_for_update() if lock else query)
    instance = result.scalar_one_or_none()
    if instance is None:
        raise NotFoundException("Connector")
    return instance


@router.get("/catalog", response_model=CatalogResponse)
async def get_connector_catalog(
    workspace_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
):
    """The connectors a user may enable.

    Declared before `/{connector_id}` so the literal path wins the match.
    """
    entries = [
        CatalogEntryResponse(
            id=entry.id,
            display_name=entry.display_name,
            description=entry.description,
            transport=entry.transport,
            auth_type=entry.auth_type,
            secret_label=entry.secret_label,
            config_fields=list(entry.config_fields),
            docs_url=entry.docs_url,
        )
        for entry in list_entries()
    ]
    return CatalogResponse(entries=entries, total=len(entries))


@router.get("", response_model=ConnectorListResponse)
async def list_connectors(
    workspace_id: str,
    usable: bool = Query(False),
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """`usable=true` returns only enabled connectors — the same parameter and meaning
    as `llm-profiles`, so agent construction reads one convention."""
    filters = [ConnectorInstance.workspace_id == workspace_id]
    if usable:
        filters.append(ConnectorInstance.status == "enabled")
    count_result = await db.execute(
        select(func.count()).select_from(ConnectorInstance).where(*filters)
    )
    total = count_result.scalar_one()
    result = await db.execute(
        select(ConnectorInstance).where(*filters).order_by(ConnectorInstance.created_at.desc())
    )
    rows = result.scalars().all()
    connected = {}
    custom_ids = [row.id for row in rows if row.auth_scope == "user"]
    if custom_ids:
        grants = await db.execute(select(ConnectorGrant.connector_id, ConnectorGrant.credentials).where(
            ConnectorGrant.connector_id.in_(custom_ids),
            ConnectorGrant.user_id == _member.user_id,
            ConnectorGrant.credentials.is_not(None),
        ))
        connected = {connector_id: _personal_tools(credential) for connector_id, credential in grants}
    connectors = [_to_response(row, _member.user_id, connected.get(row.id)) for row in rows]
    return ConnectorListResponse(connectors=connectors, total=total)


@router.post("", response_model=ConnectorResponse, status_code=201)
async def create_connector(
    workspace_id: str,
    request: ConnectorCreate,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Record a connector. It is created `pending`; enabling it is a successful test."""
    rows = await _load_rows(db, workspace_id)
    _assert_name_is_free(rows, request.name, exclude_id=None)
    if request.connector_type == "custom_mcp":
        config, encrypted, _ = _custom_config(request, current_user.id)
    else:
        entry = _entry_for(request.connector_type)
        _assert_supported(entry, current_user)
        secret = request.auth_secret.strip()
        _assert_secret_matches(entry, secret)
        _assert_config_is_complete(entry, request.config)
        config = dict(request.config)
        encrypted = encrypt_api_key(secret) if secret else None

    instance = ConnectorInstance(
        workspace_id=workspace_id,
        connector_type=request.connector_type,
        name=request.name,
        status="pending",
        auth_scope="user" if config.get("auth_type") == "oauth" else "workspace",
        auth_encrypted=encrypted,
        config=config,
        tool_names=[],
    )
    db.add(instance)
    await db.commit()
    await db.refresh(instance)
    logger.info(
        f"Connector instance {instance.id} ({instance.connector_type}) created by user {current_user.id}"
    )
    return _to_response(instance, _member.user_id)


@router.get("/{connector_id}", response_model=ConnectorResponse)
async def get_connector(
    workspace_id: str,
    connector_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    instance = await _load_instance(db, workspace_id, connector_id)
    grant = await db.get(ConnectorGrant, (instance.id, _member.user_id)) if instance.auth_scope == "user" else None
    return _to_response(instance, _member.user_id, _personal_tools(grant.credentials) if grant else None)


@router.put("/{connector_id}", response_model=ConnectorResponse)
async def update_connector(
    workspace_id: str,
    connector_id: str,
    request: ConnectorUpdate,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    instance = await _load_instance(db, workspace_id, connector_id, lock=True)
    rows = await _load_rows(db, workspace_id)
    _assert_name_is_free(rows, request.name, exclude_id=instance.id)

    if instance.connector_type == "custom_mcp":
        config, encrypted, changed = _custom_config(request, current_user.id, instance)
        instance.auth_encrypted = encrypted
        instance.auth_scope = "user" if config["auth_type"] == "oauth" else "workspace"
        if changed:
            await db.execute(delete(ConnectorGrant).where(ConnectorGrant.connector_id == instance.id))
    else:
        entry = _entry_for(instance.connector_type)
        _assert_supported(entry, current_user)
        secret = request.auth_secret.strip()
        _assert_secret_matches(entry, secret, is_update=True)
        _assert_config_is_complete(entry, request.config)
        config = dict(request.config)
        changed = bool(secret) or config != dict(instance.config or {})
        if secret:
            instance.auth_encrypted = encrypt_api_key(secret)

    instance.name = request.name
    instance.config = config
    if changed:
        instance.status = "pending"
        instance.tool_names = []
        instance.last_error = None
        instance.last_tested_at = None

    db.add(instance)
    await db.commit()
    await db.refresh(instance)
    logger.info(f"Connector instance {instance.id} updated by user {current_user.id}")
    grant = await db.get(ConnectorGrant, (instance.id, current_user.id)) if instance.auth_scope == "user" else None
    return _to_response(instance, current_user.id, _personal_tools(grant.credentials) if grant else None)


@router.delete("/{connector_id}")
async def delete_connector(
    workspace_id: str,
    connector_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Remove the row.

    A real delete, matching `llm_profiles` and `structured_outputs`. The argument the
    other way is recorded in the spec: if Phase 3 resolves connector credentials by
    joining live rows, this is what would turn a working agent into a failing one, and
    the additive fix would be a `deleted_at` column plus a filter on every read.
    """
    instance = await _load_instance(db, workspace_id, connector_id)
    await db.delete(instance)
    await db.commit()
    logger.info(f"Connector instance {instance.id} deleted")
    return {"success": True}


@router.post("/{connector_id}/test", response_model=ConnectorResponse)
async def test_connector(
    workspace_id: str,
    connector_id: str,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Probe the server and record what it answered.

    200 either way: a server that does not answer is a result to persist and show, not a
    failed request — the same shape as an LLM profile's failed connection test. Enabling
    is testing successfully; there is no second flag that can disagree with `status`.
    """
    instance = await _load_instance(db, workspace_id, connector_id)
    oauth = None
    snapshot = (instance.config, instance.auth_encrypted)
    if instance.connector_type != "custom_mcp":
        _assert_supported(_entry_for(instance.connector_type), current_user)
    elif instance.auth_scope == "user":
        grant = await db.get(ConnectorGrant, (instance.id, current_user.id))
        if grant is None or not grant.credentials:
            raise BadRequestException("Sign in to this connector before testing it.")
        oauth = ConnectorOAuth(
            _settings(instance), GrantStorage(instance.id, current_user.id, grant.credentials),
        )

    error = None
    try:
        tools = (
            await probe_connector_tools(instance, oauth=oauth) if oauth
            else await probe_connector_tools(instance)
        )
    except ConnectorProbeError as exc:
        if oauth:
            raise BadRequestException("Could not test the connector. Disconnect the account and sign in again.") from None
        error = str(exc)
        tools = []

    if instance.connector_type == "custom_mcp":
        await db.refresh(instance, with_for_update=True)
        if (instance.config, instance.auth_encrypted) != snapshot:
            raise ConflictException("Connector settings changed during testing. Run the test again.")
    if oauth:
        oauth.storage.data["tools"] = tools
        await oauth.storage.save(db)
    else:
        instance.tool_names = tools
    instance.status = "error" if error else "enabled"
    instance.last_error = error

    instance.last_tested_at = datetime.now(timezone.utc)
    db.add(instance)
    await db.commit()
    await db.refresh(instance)
    logger.info(
        f"Connector instance {instance.id} tested by user {current_user.id}: "
        f"{instance.status} ({len(instance.tool_names)} tools)"
    )
    return _to_response(instance, _member.user_id, tools if oauth else None)


def _settings(instance):
    if instance.connector_type != "custom_mcp" or instance.auth_scope != "user":
        raise BadRequestException("This connector does not use OAuth.")
    return CustomMCPConfig.model_validate({k: v for k, v in instance.config.items() if k != "chat_user_ids"})


@router.post("/oauth/callback")
async def receive_oauth_callback(
    workspace_id: str,
    request: MCPCallback,
    member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    if not request.code and not request.error:
        raise BadRequestException("The authorization code is missing.")
    result = await db.execute(
        update(ConnectorGrant)
        .where(
            ConnectorGrant.connector_id.in_(
                select(ConnectorInstance.id).where(ConnectorInstance.workspace_id == workspace_id)
            ),
            ConnectorGrant.user_id == member.user_id,
            ConnectorGrant.flow_id == request.state,
            ConnectorGrant.expires_at > datetime.now(timezone.utc),
            ConnectorGrant.callback.is_(None),
        )
        .values(callback=encrypt_api_key(json.dumps({"code": request.code, "error": request.error})))
    )
    if not result.rowcount:
        raise BadRequestException("Sign-in expired or was already completed. Start again in Connectors.")
    await db.commit()
    return {"success": True}


@router.post("/{connector_id}/oauth/start")
async def start_connector_oauth(
    workspace_id: str,
    connector_id: str,
    member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    instance = await _load_instance(db, workspace_id, connector_id)
    settings = _settings(instance)
    user_id = member.user_id
    storage = GrantStorage(connector_id, user_id)
    if settings.oauth_client == "manual":
        secret = decrypt_api_key(instance.auth_encrypted) if instance.auth_encrypted else None
        await storage.set_client_info(OAuthClientInformationFull(
            client_id=settings.client_id, client_secret=secret, issuer=settings.issuer_url,
            redirect_uris=[redirect_uri()],
            token_endpoint_auth_method=settings.client_auth_method,
        ))
    flow_id = secrets.token_urlsafe(32)
    await open_flow(connector_id, user_id, flow_id)
    # Release the request's read transaction while the user is at the provider.
    db.expunge(instance)
    await db.rollback()

    async def events():
        state = flow_id
        queue = asyncio.Queue()

        async def redirect(url):
            nonlocal state
            state = await set_flow_state(storage.key, flow_id, url)
            await queue.put({"url": url})

        async def callback():
            return await await_callback(storage.key, state)

        async def run():
            try:
                async with asyncio.timeout(FLOW_SECONDS):
                    auth = ConnectorOAuth(settings, storage, redirect_handler=redirect, callback_handler=callback)
                    tools = await probe_connector_tools(instance, oauth=auth, timeout=FLOW_SECONDS)
                    if not await storage.get_tokens():
                        raise ValueError("No OAuth token was issued.")
                    async with async_session() as session:
                        row = await session.get(ConnectorInstance, connector_id, with_for_update=True)
                        if not row or row.workspace_id != workspace_id or _settings(row) != settings:
                            raise ValueError("The connector settings changed.")
                        storage.data["tools"] = tools
                        await complete_flow(session, storage.key, state, storage.encrypt())
                        row.status = "enabled"
                        row.tool_names = []
                        row.last_error = None
                        row.last_tested_at = datetime.now(timezone.utc)
                        await session.commit()
                        await session.refresh(row)
                        response = _to_response(row, user_id, tools).model_dump(mode="json")
                await queue.put({"connector": response})
            except Exception as exc:
                logger.info(f"Custom MCP sign-in failed for {connector_id}: {type(exc).__name__}")
                await queue.put({"error": "Sign-in or testing failed. Check the OAuth settings or try again."})

        task = asyncio.create_task(run())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), 10)
                except TimeoutError:
                    yield "{}\n"
                    continue
                yield json.dumps(event) + "\n"
                if "url" not in event:
                    break
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            async with async_session() as session:
                await session.execute(update(ConnectorGrant).where(
                    ConnectorGrant.connector_id == storage.key[0], ConnectorGrant.user_id == storage.key[1],
                    ConnectorGrant.flow_id == state,
                ).values(flow_id=None, callback=None, expires_at=None))
                await session.commit()

    return StreamingResponse(
        events(), media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.delete("/{connector_id}/oauth")
async def disconnect_connector_oauth(
    workspace_id: str,
    connector_id: str,
    member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    instance = await _load_instance(db, workspace_id, connector_id)
    settings = _settings(instance)
    grant = await db.get(ConnectorGrant, (instance.id, member.user_id), with_for_update=True)
    credentials = grant.credentials if grant else None
    if grant:
        await db.delete(grant)
        await db.commit()
    revoked = True
    if credentials:
        try:
            revoked = await revoke_grant(settings, GrantStorage(instance.id, member.user_id, credentials))
        except Exception:
            revoked = False
    return {"success": True, "revoked": revoked}
