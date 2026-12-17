"""Ask the agent's own model to repair a malformed OpenUI reply.

The browser finds the problems and sends them here. The server makes one model
call with the agent's LLM profile, no tools, and stores the raw statements the
model returned on the message (`openui_repair`). The browser decides whether
the result is good enough to show. The message `content` is never modified.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.logging import logger
from app.middleware.demo import reserve_demo_run
from app.models.agent import Agent
from app.models.chat import ChatMessage, ChatSession
from app.models.execution import Execution
from app.models.llm_profile import LlmProfile
from app.models.user import User
from app.services.agent_runtime import _add_usage, _cost, build_chat_model, new_usage
from app.services.output_formats import openui_prompt
from app.utils.errors import BadRequestException, ConflictException, NotFoundException

REPAIR_TIMEOUT_SECONDS = 120
MAX_REPAIR_ATTEMPTS = 3
MAX_ISSUES = 50
MAX_ISSUE_CHARS = 300
MAX_OPENUI_CHARS = 200_000

_REPAIR_INSTRUCTIONS = """\
You are repairing an OpenUI program that has problems. The program and the list of problems are in the user message.

Rules for your answer:
- Return only the corrected or new statements, one per line, written as `name = ...`.
- Use the same names as in the program.
- To drop a reference to a name that is not defined, return the parent statement again without that reference.
- Do not write prose, explanations or code fences.
- Do not repeat statements that are already fine."""


def build_repair_messages(program: str, issues: list[str]) -> list[BaseMessage]:
    """System + user messages. Issue text comes from the browser, so it goes
    only into the user message."""
    kept = [str(issue)[:MAX_ISSUE_CHARS] for issue in issues[:MAX_ISSUES]]
    listing = "\n".join(f"- {issue}" for issue in kept) or "- (none listed)"
    system = f"{openui_prompt()}\n\n{_REPAIR_INSTRUCTIONS}"
    user = f"Program:\n{program}\n\nProblems:\n{listing}"
    return [SystemMessage(content=system), HumanMessage(content=user)]


def _reply_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
    return "".join(parts)


def _is_stale(started_at: datetime | None) -> bool:
    if started_at is None:
        return True
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - started_at
    return age > timedelta(seconds=REPAIR_TIMEOUT_SECONDS)


async def _start_attempt(
    db: AsyncSession, workspace_id: str, message_id: str, user: User | None = None
) -> dict[str, Any]:
    """Validate, then record a running attempt. Commits before returning, so no
    transaction stays open across the model call."""
    owned = (
        await db.execute(
            select(ChatSession)
            .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.id == message_id, ChatSession.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if owned is None:
        raise NotFoundException("Message")
    agent = (
        await db.execute(
            select(Agent).where(Agent.id == owned.agent_id, Agent.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if agent is None:
        raise NotFoundException("Agent")
    profile = (
        await db.get(LlmProfile, agent.llm_profile_id, options=[selectinload(LlmProfile.connection)])
        if agent.llm_profile_id
        else None
    )
    if profile is None:
        raise BadRequestException("This agent has no model to repair with")
    session_id, agent_id, params = owned.id, agent.id, dict(agent.params or {})

    # Serialise concurrent requests for one message on its row lock.
    message = (
        await db.execute(
            select(ChatMessage)
            .where(ChatMessage.id == message_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if (
        message.role != "assistant"
        or message.output_format != "openui"
        or message.status != "completed"
        or len(message.content or "") > MAX_OPENUI_CHARS
    ):
        raise ConflictException("not_repairable")

    previous = dict(message.openui_repair or {})
    attempts = int(previous.get("attempts") or 0)
    stale_execution: Execution | None = None
    if previous.get("status") == "running":
        stale_execution = await db.get(Execution, previous.get("execution_id") or "")
        if stale_execution is not None and not _is_stale(stale_execution.started_at):
            raise ConflictException("repair_in_progress")
    if attempts >= MAX_REPAIR_ATTEMPTS:
        raise ConflictException("repair_attempts_exhausted")

    # A live-demo repair reserves a run after every eligibility check; the
    # reservation commits in the attempt transaction below.
    if user is not None:
        await reserve_demo_run(db, user)

    if stale_execution is not None and stale_execution.status == "running":
        stale_execution.status = "failed"
        stale_execution.error_message = "Repair did not finish in time"
        stale_execution.completed_at = datetime.now(timezone.utc)

    execution = Execution(
        workspace_id=workspace_id,
        agent_id=agent_id,
        status="running",
        trigger_type="openui_repair",
        input_data={"kind": "openui_repair", "message_id": message_id, "session_id": session_id},
        provider=profile.provider,
        model_id=profile.model_id,
        started_at=datetime.now(timezone.utc),
    )
    db.add(execution)
    await db.flush()
    execution_id = execution.id
    message.openui_repair = {
        "attempts": attempts + 1,
        "status": "running",
        "statements": None,
        "error": None,
        "execution_id": execution_id,
    }
    program = message.content or ""
    attempt = attempts + 1
    await db.commit()
    return {
        "profile": profile,
        "params": params,
        "program": program,
        "execution_id": execution_id,
        "attempt": attempt,
    }


async def repair_openui_message(
    db: AsyncSession,
    workspace_id: str,
    message_id: str,
    issues: list[str],
    *,
    user: User | None = None,
) -> dict[str, Any]:
    started = await _start_attempt(db, workspace_id, message_id, user=user)
    profile: LlmProfile = started["profile"]
    execution_id: str = started["execution_id"]
    usage = new_usage()
    reported = False
    statements: str | None = None
    error: str | None = None
    clock = time.monotonic()
    try:
        model = build_chat_model(profile, started["params"], streaming=False)
        reply = await asyncio.wait_for(
            model.ainvoke(build_repair_messages(started["program"], issues)),
            REPAIR_TIMEOUT_SECONDS,
        )
        metadata = getattr(reply, "usage_metadata", None)
        reported = metadata is not None
        _add_usage(usage, metadata)
        statements = _reply_text(reply).strip()
    except asyncio.TimeoutError:
        error = f"The model did not answer within {REPAIR_TIMEOUT_SECONDS} seconds"
    except Exception as exc:  # noqa: BLE001 - any model failure is a failed attempt
        logger.warning("OpenUI repair call failed: %s", type(exc).__name__)
        error = (str(exc) or type(exc).__name__)[:500]
    elapsed_ms = int((time.monotonic() - clock) * 1000)

    stored = {
        "attempts": started["attempt"],
        "status": "failed" if error else "returned",
        "statements": None if error else statements,
        "error": error,
        "execution_id": execution_id,
    }
    message = (
        await db.execute(
            select(ChatMessage)
            .where(ChatMessage.id == message_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if (message.openui_repair or {}).get("execution_id") == execution_id:
        message.openui_repair = stored
    execution = await db.get(Execution, execution_id, populate_existing=True)
    if execution is not None:
        execution.status = "failed" if error else "completed"
        if reported:
            execution.token_usage = usage
            execution.cost_usd = Decimal(str(round(_cost(profile, usage), 6)))
        execution.execution_time_ms = elapsed_ms
        execution.completed_at = datetime.now(timezone.utc)
        if error:
            execution.error_message = error[:2000]
        else:
            execution.output_data = {"statements": statements}
    await db.commit()
    return stored
