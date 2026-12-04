"""Server-side policy for public demo requests."""

from datetime import datetime, timezone

from fastapi import HTTPException, Request
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.chat_file import ChatFile
from app.models.connector import ConnectorInstance
from app.models.external_database import ExternalDatabaseConnection
from app.models.llm_provider import LlmProviderConnection
from app.models.prompt import PromptTemplate
from app.models.skill import Skill
from app.models.structured_output import StructuredOutput
from app.models.tool import Tool
from app.models.user import User
from app.models.workspace import Workspace
from app.utils.errors import ForbiddenException, UnauthorizedException

DEMO_LOCKED = "You’re in demo mode. This setting is available to signed-in users."
DEMO_CHAT_LIMIT = 20

_LIMITS = {
    "/prompts": (PromptTemplate, 10, False),
    "/structured-outputs": (StructuredOutput, 10, False),
    "/skills": (Skill, 10, True),
    "/tools": (Tool, 10, True),
    "/llm-providers/test": (LlmProviderConnection, 4, False),
    "/connectors": (ConnectorInstance, 10, False),
    "/external-databases": (ExternalDatabaseConnection, 10, False),
}
_READ_SECTIONS = {
    "activity", "agents", "api-keys", "chat-files", "connectors", "executions",
    "external-databases", "files", "llm-profiles", "llm-providers", "playground",
    "prompts", "search-credentials", "skills", "structured-outputs", "tools",
}
_GENERATION = {
    "/playground/sessions/{session_id}/chat",
    "/playground/messages/{message_id}/openui-repair",
}


async def lock_demo_workspace(db: AsyncSession, workspace_id: str) -> None:
    await db.execute(
        text("select pg_advisory_xact_lock(hashtext('mokinjay.demo.workspace'), hashtext(:id))"),
        {"id": workspace_id},
    )


async def enforce_demo(request: Request, db: AsyncSession, user: User) -> None:
    now = datetime.now(timezone.utc)
    settings = get_settings()
    if not settings.DEMO_ENABLED or settings.SANDBOX_BACKEND not in {"docker", "instabox"} or user.demo_expires_at <= now:
        raise UnauthorizedException("This demo session has ended. Enter Demo Mode to start again.")

    method = request.method
    route = request.url.path
    if route in {"/api/auth/me", "/api/workspaces", "/api/cloud-connections"} and method == "GET":
        return

    workspace_id = request.path_params.get("workspace_id")
    if not workspace_id:
        raise ForbiddenException(DEMO_LOCKED)
    owned = await db.scalar(select(Workspace.id).where(Workspace.id == workspace_id, Workspace.owner_id == user.id))
    if owned is None:
        raise HTTPException(404, "Workspace not found")

    path = route.removeprefix(f"/api/workspaces/{workspace_id}")
    parameters = {str(value): f"{{{name}}}" for name, value in request.path_params.items()}
    path = "/".join(parameters.get(segment, segment) for segment in path.split("/"))
    section = path.split("/")[1] if path else ""
    if path == "/external-databases/{connection_id}/schema":
        raise ForbiddenException(DEMO_LOCKED)
    if method in {"GET", "HEAD"} and (not path or section in _READ_SECTIONS):
        return

    locked = user.demo_locked_ids or []
    if any(resource_id in locked for resource_id in request.path_params.values()):
        raise ForbiddenException(DEMO_LOCKED)

    if method == "POST" and path in _LIMITS:
        model, limit, additions_only = _LIMITS[path]
        await lock_demo_workspace(db, workspace_id)
        count = select(func.count()).select_from(model).where(model.workspace_id == workspace_id)
        if additions_only:
            count = count.where(model.id.not_in(locked))
        if await db.scalar(count) >= limit:
            raise HTTPException(409, f"Demo mode allows up to {limit} {'additional items' if additions_only else 'items'} here.")
        return

    if method == "POST" and path in _GENERATION:
        # Reserve quota before the expensive work, including repeated repair requests.
        runs = func.coalesce(User.demo_runs, 0)
        usage = await db.scalar(
            update(User).where(User.id == user.id, User.demo_expires_at > now, runs < DEMO_CHAT_LIMIT)
            .values(demo_runs=runs + 1).returning(User.demo_runs)
        )
        if usage is None:
            raise HTTPException(429, f"This demo has used its {DEMO_CHAT_LIMIT} Playground requests.")
        await db.commit()
        return

    if method == "POST" and path == "/playground/sessions/{session_id}/files":
        await lock_demo_workspace(db, workspace_id)
        uploads = await db.scalar(select(func.count()).select_from(ChatFile).where(
            ChatFile.workspace_id == workspace_id, ChatFile.origin == "chat_upload",
        ))
        if uploads >= 12:
            raise HTTPException(409, "This demo has used its 12 Playground attachments.")
        return

    if (method, path) in {
        ("PATCH", "/agents/{agent_id}/prompt"),
        ("POST", "/structured-outputs/parse-schema"),
        ("POST", "/tools/validate"),
        ("POST", "/playground/sessions"),
        ("PATCH", "/playground/sessions/{session_id}"),
        ("DELETE", "/playground/sessions/{session_id}"),
        ("DELETE", "/chat-files/{file_id}"),
    }:
        return
    if section in {"prompts", "structured-outputs", "skills", "tools", "llm-providers", "llm-profiles"} and method in {"PUT", "DELETE"}:
        return
    if method == "POST" and path in {"/llm-providers/{provider_id}/test", "/llm-providers/{provider_id}/sync"}:
        return
    if section in {"connectors", "search-credentials", "external-databases"}:
        return

    raise ForbiddenException(DEMO_LOCKED)
