"""One short completion against the configured provider. Failure text is stored as-is."""

import asyncio
import logging
from dataclasses import dataclass
from typing import Literal

import httpx

logger = logging.getLogger(__name__)

_TIMEOUT = 120.0
_CHECK_TIMEOUT = 30.0
_MAX_DETAIL = 500


@dataclass(frozen=True)
class ConnectionCheck:
    outcome: Literal["ok", "failed", "inconclusive"]
    field: Literal["api_key", "base_url", "connection"] | None = None
    error: str | None = None


@dataclass(frozen=True)
class ModelProbe:
    model_id: str
    ok: bool
    error: str | None
    auth_or_connection: bool


class LlmProbeError(Exception):
    pass


async def probe_llm(
    *,
    provider: str,
    model_id: str,
    api_key: str,
    base_url: str | None,
) -> None:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            response = await _send(client, provider, model_id, api_key, base_url)
    except httpx.TimeoutException as exc:
        raise LlmProbeError(f"Request timed out after {_TIMEOUT:.0f}s") from exc
    except httpx.RequestError as exc:
        detail = str(exc).strip().replace("\n", " ") or exc.__class__.__name__
        if len(detail) > 500:
            detail = detail[:500] + "…"
        raise LlmProbeError(f"Connection failed: {detail}") from exc

    if response.status_code >= 400:
        detail = response.text.strip().replace("\n", " ")
        if len(detail) > 500:
            detail = detail[:500] + "…"
        raise LlmProbeError(f"HTTP {response.status_code}: {detail}")


async def _send(
    client: httpx.AsyncClient,
    provider: str,
    model_id: str,
    api_key: str,
    base_url: str | None,
) -> httpx.Response:
    if provider == "anthropic":
        return await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model_id,
                "max_tokens": 16,
                "messages": [{"role": "user", "content": "ping"}],
            },
        )
    if provider == "gemini":
        return await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent",
            headers={"x-goog-api-key": api_key, "content-type": "application/json"},
            json={
                "contents": [{"parts": [{"text": "ping"}]}],
                "generationConfig": {"maxOutputTokens": 16},
            },
        )
    url = _openai_url(base_url)
    return await client.post(
        url,
        headers={"Authorization": f"Bearer {api_key}", "content-type": "application/json"},
        json={
            "model": model_id,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
        },
    )


_BAD_URL = "The base URL is not valid"
_BAD_KEY = "The API key contains characters that cannot be sent"
_INPUT_ERRORS = (httpx.InvalidURL, UnicodeError, httpx.LocalProtocolError)


def _input_failure(exc: Exception) -> tuple[str, str]:
    """Map an exception to (field, message). Never includes the API key."""
    if isinstance(exc, httpx.InvalidURL):
        return "base_url", _BAD_URL
    if isinstance(exc, (UnicodeError, httpx.LocalProtocolError)):
        return "api_key", _BAD_KEY
    logger.exception("Unexpected error during provider probe (%s)", exc.__class__.__name__)
    return "connection", f"Unexpected error: {exc.__class__.__name__}"


def _cap(text: str) -> str:
    text = text.strip().replace("\n", " ")
    return text[:_MAX_DETAIL] + "…" if len(text) > _MAX_DETAIL else text


def _scrub(text: str, api_key: str) -> str:
    return text.replace(api_key, "***") if api_key else text


def _list_url(provider: str, base_url: str | None) -> str | None:
    if provider == "anthropic":
        return "https://api.anthropic.com/v1/models"
    if provider == "gemini":
        return "https://generativelanguage.googleapis.com/v1beta/models"
    if provider == "openrouter":
        # Answers 401 without a valid key; the model list itself is public.
        return "https://openrouter.ai/api/v1/key"
    if provider == "openai" and not base_url:
        return "https://api.openai.com/v1/models"
    if not base_url:
        return None
    trimmed = base_url.rstrip("/").removesuffix("/chat/completions")
    return f"{trimmed.rstrip('/')}/models"


def _list_headers(provider: str, api_key: str) -> dict[str, str]:
    if provider == "anthropic":
        return {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    if provider == "gemini":
        return {"x-goog-api-key": api_key}
    return {"Authorization": f"Bearer {api_key}"}


async def check_connection(
    *,
    provider: str,
    api_key: str,
    base_url: str | None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ConnectionCheck:
    failure_field = "base_url" if provider == "custom" else "connection"
    url = _list_url(provider, base_url)
    if url is None:
        return ConnectionCheck("failed", "base_url", "A base URL is required")
    try:
        async with httpx.AsyncClient(timeout=_CHECK_TIMEOUT, transport=transport) as client:
            response = await client.get(url, headers=_list_headers(provider, api_key))
    except httpx.TimeoutException:
        return ConnectionCheck(
            "failed", failure_field, f"Could not reach {url}: timed out after {_CHECK_TIMEOUT:.0f}s"
        )
    except _INPUT_ERRORS as exc:
        field, message = _input_failure(exc)
        return ConnectionCheck("failed", field, message)
    except httpx.RequestError as exc:
        reason = str(exc).strip() or exc.__class__.__name__
        return ConnectionCheck(
            "failed", failure_field, _scrub(_cap(f"Could not reach {url}: {reason}"), api_key)
        )
    except Exception as exc:  # noqa: BLE001 - must never raise for bad input
        field, message = _input_failure(exc)
        return ConnectionCheck("failed", field, message)

    status = response.status_code
    if 200 <= status < 300:
        return ConnectionCheck("ok")
    if status in (401, 403):
        return ConnectionCheck("failed", "api_key", f"The API key was rejected (HTTP {status})")
    if status in (400, 404, 405, 422, 429) or status >= 500:
        return ConnectionCheck("inconclusive")
    return ConnectionCheck("failed", "connection", f"{url} answered HTTP {status}")


async def probe_models(
    *,
    provider: str,
    api_key: str,
    base_url: str | None,
    model_ids: list[str],
    limit: int = 4,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[ModelProbe]:
    semaphore = asyncio.Semaphore(limit)

    async def one(client: httpx.AsyncClient, model_id: str) -> ModelProbe:
        async with semaphore:
            try:
                response = await _send(client, provider, model_id, api_key, base_url)
            except httpx.TimeoutException:
                return ModelProbe(model_id, False, f"Request timed out after {_TIMEOUT:.0f}s", True)
            except _INPUT_ERRORS as exc:
                return ModelProbe(model_id, False, _input_failure(exc)[1], True)
            except httpx.RequestError as exc:
                reason = str(exc).strip() or exc.__class__.__name__
                text = _scrub(_cap(f"Connection failed: {reason}"), api_key)
                return ModelProbe(model_id, False, text, True)
            except Exception as exc:  # noqa: BLE001 - must never raise for bad input
                return ModelProbe(model_id, False, _input_failure(exc)[1], True)
        if response.status_code >= 400:
            detail = _scrub(_cap(response.text), api_key)
            return ModelProbe(
                model_id,
                False,
                f"HTTP {response.status_code}: {detail}",
                response.status_code in (401, 403),
            )
        return ModelProbe(model_id, True, None, False)

    async with httpx.AsyncClient(timeout=_TIMEOUT, transport=transport) as client:
        return list(await asyncio.gather(*(one(client, m) for m in model_ids)))


def _openai_url(base_url: str | None) -> str:
    if not base_url:
        return "https://api.openai.com/v1/chat/completions"
    trimmed = base_url.rstrip("/")
    if trimmed.endswith("/chat/completions"):
        return trimmed
    return f"{trimmed}/chat/completions"
