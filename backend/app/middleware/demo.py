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
from app.services.demo_workspace import live_demo_enabled
from app.utils.errors import ForbiddenException, UnauthorizedException

DEMO_LOCKED = "You’re in demo mode. This setting is available to signed-in users."
DEMO_CHAT_LIMIT = 20
DEMO_CHAT_UPLOAD_LIMIT = 12

_W = "/api/workspaces/{workspace_id}"

# Every operation a recorded guest may call. The key is (HTTP method, matched
# route template), so an unlisted route in an otherwise browsable section is
# denied by default. Reads re-use the normal workspace and role checks.
RECORDED_OPERATIONS = frozenset(
    {
        ("GET", "/api/auth/me"),
        ("GET", "/api/workspaces"),
        ("GET", "/api/cloud-connections"),
        ("GET", _W),
        ("GET", f"{_W}/members"),
        ("GET", f"{_W}/activity/summary"),
        ("GET", f"{_W}/activity/logs"),
        ("GET", f"{_W}/activity/logs/{{execution_id}}"),
        ("GET", f"{_W}/activity/sessions"),
        ("GET", f"{_W}/agents"),
        ("GET", f"{_W}/agents/options"),
        ("GET", f"{_W}/agents/{{agent_id}}"),
        ("GET", f"{_W}/api-keys"),
        ("GET", f"{_W}/api-keys/{{key_id}}"),
        ("GET", f"{_W}/api-keys/{{key_id}}/usage"),
        ("GET", f"{_W}/chat-files/{{file_id}}"),
        ("GET", f"{_W}/chat-files/{{file_id}}/download"),
        ("GET", f"{_W}/chat-files/{{file_id}}/preview"),
        ("GET", f"{_W}/connectors"),
        ("GET", f"{_W}/connectors/catalog"),
        ("GET", f"{_W}/connectors/{{connector_id}}"),
        ("GET", f"{_W}/executions"),
        ("GET", f"{_W}/executions/{{execution_id}}"),
        ("GET", f"{_W}/external-databases"),
        ("GET", f"{_W}/external-databases/{{connection_id}}"),
        ("GET", f"{_W}/files/documents"),
        ("GET", f"{_W}/files/documents/{{document_id}}/download"),
        ("GET", f"{_W}/files/folders"),
        ("GET", f"{_W}/llm-profiles"),
        ("GET", f"{_W}/llm-profiles/context-window"),
        ("GET", f"{_W}/llm-providers"),
        ("GET", f"{_W}/playground/sessions"),
        ("GET", f"{_W}/playground/sessions/{{session_id}}"),
        ("GET", f"{_W}/prompts"),
        ("GET", f"{_W}/prompts/{{prompt_id}}"),
        ("GET", f"{_W}/search-credentials"),
        ("GET", f"{_W}/skills"),
        ("GET", f"{_W}/skills/reference-menu"),
        ("GET", f"{_W}/skills/{{skill_id}}"),
        ("GET", f"{_W}/structured-outputs"),
        ("GET", f"{_W}/structured-outputs/{{output_id}}"),
        ("GET", f"{_W}/tools"),
        ("GET", f"{_W}/tools/builtin"),
        ("GET", f"{_W}/tools/{{tool_id}}"),
    }
)

# Additional operations the legacy live demo (DEMO_MODELS configured) allows.
# Generation is approved here but each endpoint still reserves its run atomically.
LIVE_WRITE_OPERATIONS = frozenset(
    {
        ("PATCH", f"{_W}/agents/{{agent_id}}/prompt"),
        ("POST", f"{_W}/structured-outputs/parse-schema"),
        ("POST", f"{_W}/tools/validate"),
        ("POST", f"{_W}/playground/sessions"),
        ("PATCH", f"{_W}/playground/sessions/{{session_id}}"),
        ("DELETE", f"{_W}/playground/sessions/{{session_id}}"),
        ("POST", f"{_W}/playground/sessions/{{session_id}}/chat"),
        ("POST", f"{_W}/playground/sessions/{{session_id}}/files"),
        ("POST", f"{_W}/playground/messages/{{message_id}}/openui-repair"),
        ("POST", f"{_W}/prompts"),
        ("PUT", f"{_W}/prompts/{{prompt_id}}"),
        ("DELETE", f"{_W}/prompts/{{prompt_id}}"),
        ("POST", f"{_W}/structured-outputs"),
        ("PUT", f"{_W}/structured-outputs/{{output_id}}"),
        ("DELETE", f"{_W}/structured-outputs/{{output_id}}"),
        ("POST", f"{_W}/skills"),
        ("PUT", f"{_W}/skills/{{skill_id}}"),
        ("DELETE", f"{_W}/skills/{{skill_id}}"),
        ("POST", f"{_W}/tools"),
        ("PUT", f"{_W}/tools/{{tool_id}}"),
        ("DELETE", f"{_W}/tools/{{tool_id}}"),
        ("POST", f"{_W}/llm-providers/test"),
        ("POST", f"{_W}/llm-providers/{{provider_id}}/test"),
        ("POST", f"{_W}/llm-providers/{{provider_id}}/sync"),
        ("DELETE", f"{_W}/llm-providers/{{provider_id}}"),
        ("POST", f"{_W}/llm-profiles/{{profile_id}}/test"),
        ("DELETE", f"{_W}/llm-profiles/{{profile_id}}"),
        ("POST", f"{_W}/connectors"),
        ("PUT", f"{_W}/connectors/{{connector_id}}"),
        ("DELETE", f"{_W}/connectors/{{connector_id}}"),
        ("POST", f"{_W}/connectors/{{connector_id}}/test"),
        ("DELETE", f"{_W}/connectors/{{connector_id}}/oauth"),
        ("POST", f"{_W}/external-databases"),
        ("PATCH", f"{_W}/external-databases/{{connection_id}}"),
        ("DELETE", f"{_W}/external-databases/{{connection_id}}"),
        ("PUT", f"{_W}/search-credentials/{{provider}}"),
        ("DELETE", f"{_W}/search-credentials/{{provider}}"),
        ("DELETE", f"{_W}/chat-files/{{file_id}}"),
    }
)

# Total limits count every row (including the protected starters); addition
# limits count only visitor-created rows.
TOTAL_LIMITS = {
    ("POST", f"{_W}/prompts"): (PromptTemplate, 10),
    ("POST", f"{_W}/structured-outputs"): (StructuredOutput, 10),
    ("POST", f"{_W}/llm-providers/test"): (LlmProviderConnection, 4),
    ("POST", f"{_W}/connectors"): (ConnectorInstance, 10),
    ("POST", f"{_W}/external-databases"): (ExternalDatabaseConnection, 10),
}
ADDITION_LIMITS = {
    ("POST", f"{_W}/skills"): (Skill, 10),
    ("POST", f"{_W}/tools"): (Tool, 10),
}


async def lock_demo_workspace(db: AsyncSession, workspace_id: str) -> None:
    await db.execute(
        text("select pg_advisory_xact_lock(hashtext('mokinjay.demo.workspace'), hashtext(:id))"),
        {"id": workspace_id},
    )


async def enforce_demo_limit(
    db: AsyncSession, workspace_id: str, user: User, operation: tuple[str, str]
) -> None:
    """Apply a live-demo create limit under the workspace transaction lock."""
    if operation in TOTAL_LIMITS:
        model, limit = TOTAL_LIMITS[operation]
        additions_only = False
    elif operation in ADDITION_LIMITS:
        model, limit = ADDITION_LIMITS[operation]
        additions_only = True
    else:
        return
    await lock_demo_workspace(db, workspace_id)
    locked = user.demo_locked_ids or []
    count = select(func.count()).select_from(model).where(model.workspace_id == workspace_id)
    if additions_only:
        count = count.where(model.id.not_in(locked))
    if await db.scalar(count) >= limit:
        label = "additional items" if additions_only else "items"
        raise HTTPException(409, f"Demo mode allows up to {limit} {label} here.")


async def reserve_demo_run(db: AsyncSession, user: User) -> None:
    """Atomically reserve one live-demo model run; the caller owns the commit.

    A regular user is a no-op. A demo reservation rolls back with the execution
    if the caller's transaction fails, and never commits on its own.
    """
    if user.demo_expires_at is None:
        return
    now = datetime.now(timezone.utc)
    runs = func.coalesce(User.demo_runs, 0)
    usage = await db.scalar(
        update(User)
        .where(User.id == user.id, User.demo_expires_at > now, runs < DEMO_CHAT_LIMIT)
        .values(demo_runs=runs + 1)
        .returning(User.demo_runs)
    )
    if usage is None:
        raise HTTPException(
            429, f"This demo has used its {DEMO_CHAT_LIMIT} Playground requests."
        )


def _matched_operation(request: Request) -> tuple[str, str] | None:
    """The framework's matched route template plus the HTTP method."""
    context = (request.scope.get("fastapi") or {}).get("effective_route_context")
    template = getattr(context, "path", None)
    if template is None:
        route = request.scope.get("route")
        template = getattr(route, "path", None)
    if template is None:
        return None
    method = "GET" if request.method == "HEAD" else request.method
    return method, template


async def enforce_demo(request: Request, db: AsyncSession, user: User) -> None:
    now = datetime.now(timezone.utc)
    settings = get_settings()
    if not settings.DEMO_ENABLED or settings.SANDBOX_BACKEND not in {"docker", "instabox"} or user.demo_expires_at <= now:
        raise UnauthorizedException("This demo session has ended. Enter Demo Mode to start again.")

    operation = _matched_operation(request)
    live = live_demo_enabled()
    allowed = RECORDED_OPERATIONS | (LIVE_WRITE_OPERATIONS if live else frozenset())
    if operation is None or operation not in allowed:
        raise ForbiddenException(DEMO_LOCKED)

    workspace_id = request.path_params.get("workspace_id")
    if workspace_id is not None:
        owned = await db.scalar(
            select(Workspace.id).where(Workspace.id == workspace_id, Workspace.owner_id == user.id)
        )
        if owned is None:
            raise HTTPException(404, "Workspace not found")

    method, _template = operation
    if method != "GET":
        locked = user.demo_locked_ids or []
        if any(resource_id in locked for resource_id in request.path_params.values()):
            raise ForbiddenException(DEMO_LOCKED)
        if not live:
            raise ForbiddenException(DEMO_LOCKED)
        if workspace_id is not None:
            if operation == (
                "POST",
                f"{_W}/playground/sessions/{{session_id}}/files",
            ):
                await lock_demo_workspace(db, workspace_id)
                uploads = await db.scalar(
                    select(func.count())
                    .select_from(ChatFile)
                    .where(
                        ChatFile.workspace_id == workspace_id,
                        ChatFile.origin == "chat_upload",
                    )
                )
                if uploads >= DEMO_CHAT_UPLOAD_LIMIT:
                    raise HTTPException(
                        409,
                        f"This demo has used its {DEMO_CHAT_UPLOAD_LIMIT} Playground attachments.",
                    )
            else:
                await enforce_demo_limit(db, workspace_id, user, operation)

    if method == "GET":
        return
