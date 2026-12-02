"""Fail-safe settings and tool middleware for agent runs.

A tool that raises must not crash the run. Transient errors are retried, every
other failure goes back to the model as an error `ToolMessage`, and a tool that
keeps failing is switched off for the rest of the run. All values here are global,
not per agent.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
from langchain.agents.middleware import (
    ModelRetryMiddleware,
    ToolErrorMiddleware,
    ToolRetryMiddleware,
)
from langchain.agents.middleware.types import AgentMiddleware, ToolCallRequest
from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.messages import AIMessage, ToolMessage

from app.logging import logger

TOOL_MAX_RETRIES = 2
TOOL_RETRY_INITIAL_DELAY_S = 1.0
TOOL_RETRY_BACKOFF = 2.0
TOOL_RETRY_MAX_DELAY_S = 4.0
TOOL_FAILURE_LIMIT_PER_RUN = 3
TOOL_BLOCKED_MESSAGE = (
    "This tool is not available right now. Continue without it or tell the user."
)

# Most model-and-tool rounds one run (main agent or subagent) may take. A round is
# one model call plus its tool step (two LangGraph steps) and the final answer is
# one more step. LangGraph stops a run when its step count reaches the limit, so
# the limit is one above the steps the run needs.
MAX_TOOL_ROUNDS = 150


def run_config() -> dict[str, Any]:
    """Config every agent graph run is started with.

    Passed at the call site because `astream_events` replaces the limit that
    `create_agent` binds to the graph with LangChain's default of 25 steps.
    """
    return {"recursion_limit": 2 * MAX_TOOL_ROUNDS + 2}


# Model call retry policy, per agent (`agents.params.retry_policy`). "default" follows
# the platform default, which is transient errors only.
RETRY_POLICIES = ("default", "transient", "all")
MODEL_MAX_RETRIES_TRANSIENT = 2
MODEL_MAX_RETRIES_ALL = 5
MODEL_ATTEMPT_FAILED_EVENT = "model_attempt_failed"


# Sandbox queue limits (used by the sandbox session, per workspace).
SANDBOX_QUEUE_MAX_WAIT_S = 120
SANDBOX_QUEUE_MAX_WAITERS = 20

_TRANSIENT_STATUS = {429, 500, 502, 503, 504}
_MAX_MESSAGE_CHARS = 300
_URL_CREDENTIALS = re.compile(r"://[^@/\s]+@")


def _status_code(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if code is None:
        code = getattr(getattr(exc, "response", None), "status_code", None)
    return code if isinstance(code, int) else None


class ToolTimeoutError(Exception):
    """A tool hit the per-call ceiling. Deliberately not a TimeoutError: it is
    never retried (a non-idempotent write could repeat), only reported."""


def is_transient(exc: BaseException) -> bool:
    """True for errors worth retrying: timeouts, connection and transport faults, 429/5xx."""
    if isinstance(exc, ToolTimeoutError):
        return False
    if isinstance(
        exc, (TimeoutError, asyncio.TimeoutError, ConnectionError, httpx.TransportError)
    ):
        return True
    return _status_code(exc) in _TRANSIENT_STATUS


def short_message(exc: BaseException) -> str:
    """One line, credentials in URLs masked, capped. Safe to log or show the model."""
    text = _URL_CREDENTIALS.sub("://***@", " ".join(str(exc).split()))
    if len(text) > _MAX_MESSAGE_CHARS:
        text = text[: _MAX_MESSAGE_CHARS - 3] + "..."
    return text


def tool_error_message(exc: Exception, request: ToolCallRequest) -> str:
    """Log one warning (no traceback) and return the text the model will see."""
    name = request.tool.name if request.tool else request.tool_call["name"]
    message = short_message(exc)
    kind = type(exc).__name__
    logger.warning("Tool %s failed: %s: %s", name, kind, message)
    return (
        f"`{name}` failed ({kind}): {message}. "
        "It is not available right now; continue without it or tell the user."
    )


class ToolFailureLimitMiddleware(AgentMiddleware):
    """Stop running a tool once it has failed `TOOL_FAILURE_LIMIT_PER_RUN` times.

    Only calls whose final result is an error `ToolMessage` count, so place this
    outside `ToolErrorMiddleware`. Counts live on the instance; build a new one
    for every graph so they reset each run.
    """

    def __init__(self) -> None:
        super().__init__()
        self.tools = []
        self._failures: dict[str, int] = {}

    @staticmethod
    def _name(request: ToolCallRequest) -> str:
        return request.tool.name if request.tool else request.tool_call["name"]

    def _blocked(self, request: ToolCallRequest) -> ToolMessage | None:
        name = self._name(request)
        if self._failures.get(name, 0) < TOOL_FAILURE_LIMIT_PER_RUN:
            return None
        return ToolMessage(
            content=TOOL_BLOCKED_MESSAGE,
            tool_call_id=request.tool_call["id"],
            name=name,
            status="error",
        )

    def _record(self, request: ToolCallRequest, result: Any) -> None:
        if isinstance(result, ToolMessage) and result.status == "error":
            name = self._name(request)
            self._failures[name] = self._failures.get(name, 0) + 1

    def wrap_tool_call(self, request, handler):
        blocked = self._blocked(request)
        if blocked is not None:
            return blocked
        result = handler(request)
        self._record(request, result)
        return result

    async def awrap_tool_call(self, request, handler):
        blocked = self._blocked(request)
        if blocked is not None:
            return blocked
        result = await handler(request)
        self._record(request, result)
        return result


def tool_middleware() -> list[AgentMiddleware]:
    """A fresh stack, outermost first: failure limit, error to model, retry."""
    return [
        ToolFailureLimitMiddleware(),
        ToolErrorMiddleware(on_error=tool_error_message),
        ToolRetryMiddleware(
            max_retries=TOOL_MAX_RETRIES,
            retry_on=is_transient,
            on_failure="error",
            backoff_factor=TOOL_RETRY_BACKOFF,
            initial_delay=TOOL_RETRY_INITIAL_DELAY_S,
            max_delay=TOOL_RETRY_MAX_DELAY_S,
            jitter=True,
        ),
    ]


def retry_after_seconds(exc: BaseException) -> float | None:
    """A provider's `Retry-After` header in seconds, when the error carries a response."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after") if hasattr(headers, "get") else None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


class ModelAttemptNotifier(AgentMiddleware):
    """Innermost model middleware: report each failed attempt, then re-raise.

    Logs one WARNING line and dispatches `model_attempt_failed`, so the stream can drop
    the attempt's partial output before the retry runs. A valid `Retry-After` within
    the largest configured delay is waited out here, before the retry's own backoff.
    """

    def __init__(self) -> None:
        super().__init__()
        self.tools = []
        self._attempts = 0

    async def awrap_model_call(self, request, handler):
        try:
            return await handler(request)
        except Exception as exc:
            self._attempts += 1
            logger.warning("Model call failed (attempt %d): %s", self._attempts, type(exc).__name__)
            try:
                await adispatch_custom_event(MODEL_ATTEMPT_FAILED_EVENT, {})
            except RuntimeError:
                pass  # no run context (direct invoke in tests)
            delay = retry_after_seconds(exc)
            if delay is not None and delay <= TOOL_RETRY_MAX_DELAY_S:
                await asyncio.sleep(delay)
            raise


def model_middleware(policy: str | None) -> list[AgentMiddleware]:
    """A fresh model stack, outermost first: retry per policy, then the notifier."""
    retry_all = policy == "all"
    return [
        ModelRetryMiddleware(
            max_retries=MODEL_MAX_RETRIES_ALL if retry_all else MODEL_MAX_RETRIES_TRANSIENT,
            retry_on=(lambda exc: isinstance(exc, Exception)) if retry_all else is_transient,
            on_failure="error",
            backoff_factor=TOOL_RETRY_BACKOFF,
            initial_delay=TOOL_RETRY_INITIAL_DELAY_S,
            max_delay=TOOL_RETRY_MAX_DELAY_S,
            jitter=True,
        ),
        ModelAttemptNotifier(),
    ]


# Fields of an OpenRouter reasoning detail whose value is content and may legitimately
# repeat; every other string field is metadata sent unchanged on each streamed chunk.
_REASONING_CONTENT_KEYS = frozenset({"text", "summary", "data", "signature"})


def _undo_repeat(value: str) -> str:
    """"abcabcabc" -> "abc"; a value that is not a whole repeat is returned unchanged."""
    size = len(value)
    for period in range(1, size // 2 + 1):
        if size % period == 0 and value[:period] * (size // period) == value:
            return value[:period]
    return value


def repair_reasoning_details(details: list) -> list:
    """Undo langchain-core's concatenation of repeated metadata in streamed reasoning details.

    Chunks that share an `index` are merged and their strings joined, so `format` (sent on
    every chunk) becomes "unknownunknown...". OpenRouter wants reasoning_details back as
    the model produced them. Content fields (text, summary, data, signature) are kept.
    """
    repaired = []
    for detail in details:
        if not isinstance(detail, dict):
            repaired.append(detail)
            continue
        repaired.append({
            key: _undo_repeat(value)
            if isinstance(value, str) and key not in _REASONING_CONTENT_KEYS and key != "type"
            else value
            for key, value in detail.items()
        })
    return repaired


def _repaired_messages(messages: list) -> list:
    out = []
    for message in messages:
        details = getattr(message, "additional_kwargs", {}).get("reasoning_details")
        if isinstance(message, AIMessage) and isinstance(details, list):
            kwargs = {**message.additional_kwargs, "reasoning_details": repair_reasoning_details(details)}
            message = message.model_copy(update={"additional_kwargs": kwargs})
        out.append(message)
    return out


class ReasoningDetailsRepair(AgentMiddleware):
    """OpenRouter only: repair reasoning_details in the history before each model call.

    Works around a LangChain streaming-merge bug (see `repair_reasoning_details`). The
    stored history is not changed; the model gets repaired copies.
    """

    def __init__(self) -> None:
        super().__init__()
        self.tools = []

    def wrap_model_call(self, request, handler):
        return handler(request.override(messages=_repaired_messages(request.messages)))

    async def awrap_model_call(self, request, handler):
        return await handler(request.override(messages=_repaired_messages(request.messages)))
