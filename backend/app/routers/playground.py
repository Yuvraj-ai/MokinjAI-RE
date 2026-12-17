"""Playground chat sessions (spec §5, plan Task 2).

A session is a server-owned thread for one agent. The client never sends
history — `POST .../sessions/{id}/chat` (Task 4) takes only the new message.
Reads are viewer, writes are editor; a session in another workspace is a 404,
never a 403 leak.
"""

import asyncio
import json
from collections.abc import Sequence
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.logging import logger
from app.middleware.demo import lock_demo_workspace, reserve_demo_run
from app.models.user import User
from app.middleware.rbac import require_workspace_role
from app.models.agent import Agent
from app.models.chat import ChatMessage, ChatSession
from app.models.chat_file import ChatFile
from app.models.execution import Execution
from app.models.llm_profile import LlmProfile
from app.models.workspace import WorkspaceMember
from app.schemas.chat_file import ChatFileResponse
from app.schemas.playground import (
    ChatSessionCreate,
    ChatSessionDetailResponse,
    ChatSessionListResponse,
    ChatSessionResponse,
    ChatSessionUpdate,
    ChatMessageResponse,
    OpenUIRepairRequest,
    PlaygroundChatRequest,
)
from app.services.agent_runtime import stream_turn
from app.middleware.auth import get_current_user
from app.models.user import User
from app.services.chat_files import (
    check_attachment_ids,
    chat_upload_ceiling,
    mark_session_files_deleted,
    prepare_attachments,
    store_chat_upload,
    to_response as chat_file_response,
)
from app.services.file_sweeper import purge_in_background
from app.services.openui_repair import repair_openui_message
from app.services.output_formats import (
    DEFAULT_OUTPUT_FORMAT,
    UnsupportedOutputFormat,
    require_supported,
)
from app.services.storage import get_storage
from app.utils.errors import BadRequestException, NotFoundException

router = APIRouter()

_SESSION_LIST_CAP = 200
_DEMO_SESSIONS_PER_AGENT = 10

# Idle SSE streams emit a comment ping at this cadence. The ping is load
# bearing twice over: uvicorn only notices a gone client when a write fails,
# so a hung turn (unreachable MCP server, stuck tool) with nothing to say
# used to sit "running" forever, and proxies quietly buffer quiet streams.
_SSE_PING_SECONDS = 15.0


def _sse(events):
    """SSE frames from the runtime's event dicts, with idle pings.

    A pump task iterates the runtime generator into a queue so the frame loop
    can wait with a timeout; closing the frame generator cancels the pump,
    whose cancellation propagates into the runtime generator's own cleanup
    (finalizing the assistant message as stopped)."""
    async def generate():
        queue: asyncio.Queue = asyncio.Queue()

        async def pump():
            try:
                async for event in events:
                    await queue.put(event)
            except BaseException as exc:
                await queue.put(exc)
            else:
                await queue.put(None)

        task = asyncio.create_task(pump())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(
                        queue.get(), timeout=_SSE_PING_SECONDS
                    )
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if item is None:
                    break
                if isinstance(item, BaseException):
                    raise item
                yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"
        finally:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    return generate()


@router.post("/sessions/{session_id}/chat")
async def chat_in_session(
    workspace_id: str,
    session_id: str,
    request: PlaygroundChatRequest,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """One playground turn. The client sends only the new message — history is
    server-owned. Each turn records one Execution (trigger_type=chat)."""
    chat_session = await _load_session(db, workspace_id, session_id)
    # The frontend greys out OpenUI for small models, but this is the check that
    # counts: it uses the agent's current profile, not what the page last saw.
    agent = await _load_agent(db, workspace_id, chat_session.agent_id)
    profile = (
        await db.get(LlmProfile, agent.llm_profile_id, options=[selectinload(LlmProfile.connection)])
        if agent.llm_profile_id
        else None
    )
    try:
        require_supported(request.output_format, profile.context_window if profile else None)
    except UnsupportedOutputFormat as exc:
        raise BadRequestException(str(exc))
    # The linking rule, the counts, the sizes and the switches are checked before anything
    # is stored (400 codes); `stream_turn` checks again inside its own transaction.
    attachment_ids = list(request.attachment_ids)
    if attachment_ids:
        check_attachment_ids(attachment_ids)
        await prepare_attachments(
            db,
            workspace_id=workspace_id,
            session_id=chat_session.id,
            agent=agent,
            profile=profile,
            ids=attachment_ids,
        )
    # Reserve a live-demo run only after all request validation succeeds; the
    # reservation commits together with the execution row below.
    await reserve_demo_run(db, current_user)
    input_data = {"content": request.content, "output_format": request.output_format}
    if attachment_ids:
        input_data["attachment_ids"] = attachment_ids
    execution = Execution(
        workspace_id=workspace_id,
        agent_id=chat_session.agent_id,
        status="running",
        trigger_type="chat",
        input_data=input_data,
        started_at=datetime.now(timezone.utc),
    )
    db.add(execution)
    await db.commit()
    await db.refresh(execution)

    return StreamingResponse(
        _sse(
            stream_turn(
                workspace_id,
                chat_session.id,
                request.content,
                execution.id,
                output_format=request.output_format,
                emit_content_reset=True,
                file_features=True,
                attachment_ids=attachment_ids,
                actor_id=_member.user_id,
            )
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


_UPLOAD_READ_CHUNK = 1024 * 1024


@router.post("/sessions/{session_id}/files", response_model=ChatFileResponse, status_code=201)
async def upload_session_file(
    workspace_id: str,
    session_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Attach a document to a session before the next message. The agent and model come
    from the session, never from the request. A session made through `/v1` is a 404."""
    chat_session = await _load_session(db, workspace_id, session_id)
    if chat_session.api_key_id is not None:
        raise NotFoundException("Chat session")
    agent = await _load_agent(db, workspace_id, chat_session.agent_id)
    profile = (
        await db.get(LlmProfile, agent.llm_profile_id, options=[selectinload(LlmProfile.connection)])
        if agent.llm_profile_id
        else None
    )
    ceiling = chat_upload_ceiling()
    payload = bytearray()
    while True:
        chunk = await file.read(_UPLOAD_READ_CHUNK)
        if not chunk:
            break
        payload.extend(chunk)
        if len(payload) > ceiling:
            raise BadRequestException("file_too_large")
    row = await store_chat_upload(
        db,
        get_storage(),
        session=chat_session,
        agent=agent,
        profile=profile,
        user_id=current_user.id,
        filename=file.filename or "",
        data=bytes(payload),
    )
    return chat_file_response(row)


@router.post("/messages/{message_id}/openui-repair")
async def repair_openui_reply(
    workspace_id: str,
    message_id: str,
    request: OpenUIRepairRequest,
    current_user: User = Depends(get_current_user),
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """One model call that asks the agent's own model to fix a malformed OpenUI
    reply. The raw statements are stored on the message; its content is not."""
    return await repair_openui_message(
        db, workspace_id, message_id, request.issues, user=current_user
    )


def _to_response(row: ChatSession) -> ChatSessionResponse:
    return ChatSessionResponse(
        id=row.id,
        workspace_id=row.workspace_id,
        agent_id=row.agent_id,
        title=row.title,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_message_response(
    row: ChatMessage, attachments: Sequence[ChatFileResponse] = ()
) -> ChatMessageResponse:
    return ChatMessageResponse(
        id=row.id,
        session_id=row.session_id,
        role=row.role,
        content=row.content,
        reasoning=row.reasoning,
        activity=row.activity,
        structured=row.structured,
        status=row.status,
        usage=row.usage,
        cost_usd=float(row.cost_usd) if row.cost_usd is not None else None,
        execution_id=row.execution_id,
        output_format=row.output_format or DEFAULT_OUTPUT_FORMAT,
        openui_repair=row.openui_repair,
        attachments=list(attachments),
        created_at=row.created_at,
    )


async def _attachments_by_message(
    db: AsyncSession, workspace_id: str, session_id: str
) -> dict[str, list[ChatFileResponse]]:
    """Every linked chat file of the session in one query, grouped by message id.

    Files persisted in one turn share a created_at (the transaction's now()), so the
    filename and id break ties into a stable order.
    """
    rows = (
        (
            await db.execute(
                select(ChatFile)
                .where(
                    ChatFile.workspace_id == workspace_id,
                    ChatFile.session_id == session_id,
                    ChatFile.message_id.is_not(None),
                )
                .order_by(ChatFile.created_at, ChatFile.filename, ChatFile.id)
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(timezone.utc)
    grouped: dict[str, list[ChatFileResponse]] = {}
    for row in rows:
        grouped.setdefault(row.message_id, []).append(chat_file_response(row, now))
    return grouped


async def _load_session(
    db: AsyncSession, workspace_id: str, session_id: str
) -> ChatSession:
    row = (
        await db.execute(
            select(ChatSession).where(
                ChatSession.id == session_id,
                ChatSession.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundException("Chat session")
    return row


async def _load_agent(db: AsyncSession, workspace_id: str, agent_id: str) -> Agent:
    agent = (
        await db.execute(
            select(Agent).where(
                Agent.id == agent_id, Agent.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    if agent is None:
        raise NotFoundException("Agent")
    return agent


@router.get("/sessions", response_model=ChatSessionListResponse)
async def list_sessions(
    workspace_id: str,
    agent_id: str | None = None,
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    filters = [ChatSession.workspace_id == workspace_id]
    if agent_id is not None:
        filters.append(ChatSession.agent_id == agent_id)
    total = (
        await db.execute(
            select(func.count()).select_from(ChatSession).where(*filters)
        )
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(ChatSession)
                .where(*filters)
                .order_by(ChatSession.updated_at.desc())
                .limit(_SESSION_LIST_CAP)
            )
        )
        .scalars()
        .all()
    )
    return ChatSessionListResponse(
        sessions=[_to_response(row) for row in rows], total=total
    )


@router.post("/sessions", response_model=ChatSessionResponse, status_code=201)
async def create_session(
    workspace_id: str,
    request: ChatSessionCreate,
    member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    await _load_agent(db, workspace_id, request.agent_id)
    user = await db.get(User, member.user_id)
    if user is not None and user.demo_expires_at is not None:
        await lock_demo_workspace(db, workspace_id)
        old_sessions = await db.scalars(
            select(ChatSession).where(ChatSession.workspace_id == workspace_id, ChatSession.agent_id == request.agent_id)
            .order_by(ChatSession.created_at.desc(), ChatSession.id.desc())
            .offset(_DEMO_SESSIONS_PER_AGENT - 1)
        )
        for old in old_sessions:
            await mark_session_files_deleted(db, old.id)
            await db.delete(old)
    row = ChatSession(
        workspace_id=workspace_id,
        agent_id=request.agent_id,
        title="New session",
        created_by=member.user_id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    logger.info(f"Playground session {row.id} created for agent {row.agent_id}")
    return _to_response(row)


@router.get("/sessions/{session_id}", response_model=ChatSessionDetailResponse)
async def get_session(
    workspace_id: str,
    session_id: str,
    _member: WorkspaceMember = Depends(require_workspace_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    row = await _load_session(db, workspace_id, session_id)
    messages = (
        (
            await db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.seq)
            )
        )
        .scalars()
        .all()
    )
    attachments = await _attachments_by_message(db, workspace_id, session_id)
    detail = ChatSessionDetailResponse(
        **_to_response(row).model_dump(),
        messages=[
            _to_message_response(message, attachments.get(message.id, []))
            for message in messages
        ],
    )
    return detail


@router.patch("/sessions/{session_id}", response_model=ChatSessionResponse)
async def rename_session(
    workspace_id: str,
    session_id: str,
    request: ChatSessionUpdate,
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    row = await _load_session(db, workspace_id, session_id)
    if request.title is not None:
        title = request.title.strip()
        if not title:
            raise BadRequestException("The session title cannot be empty")
        row.title = title[:255]
    await db.commit()
    await db.refresh(row)
    return _to_response(row)


@router.delete("/sessions/{session_id}")
async def delete_session(
    workspace_id: str,
    session_id: str,
    background: BackgroundTasks,
    _member: WorkspaceMember = Depends(require_workspace_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    row = await _load_session(db, workspace_id, session_id)
    await mark_session_files_deleted(db, session_id)
    await db.delete(row)
    await db.commit()
    background.add_task(purge_in_background, get_storage())
    logger.info(f"Playground session {session_id} deleted")
    return {"success": True}
