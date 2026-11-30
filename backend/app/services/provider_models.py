"""List the models an API key can use, with the provider's own limits where it reports them."""

import logging
from dataclasses import dataclass, field as dc_field
from typing import Any, Literal

import httpx

from app.services.llm_probe import (
    _BAD_KEY,
    _CHECK_TIMEOUT,
    _INPUT_ERRORS,
    _cap,
    _input_failure,
    _list_headers,
    _scrub,
)

logger = logging.getLogger(__name__)

_MAX_PAGES = 20
_SUPPORTED = ("openai", "anthropic", "gemini")
_URLS = {
    "openai": "https://api.openai.com/v1/models",
    "anthropic": "https://api.anthropic.com/v1/models",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models",
}


@dataclass(frozen=True)
class ListedModel:
    model_id: str
    display_name: str | None
    context_window: int | None
    max_output_tokens: int | None
    chat: bool | None
    image_input: bool | None = None


@dataclass(frozen=True)
class ListResult:
    ok: bool
    field: Literal["api_key", "connection"] | None = None
    error: str | None = None
    models: list[ListedModel] = dc_field(default_factory=list)


class _Failure(Exception):
    def __init__(self, field: Literal["api_key", "connection"], error: str):
        self.field = field
        self.error = error


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _anthropic_image_input(item: dict[str, Any]) -> bool | None:
    """`capabilities.image_input.supported`; any other shape means the provider did not say."""
    caps = item.get("capabilities")
    image = caps.get("image_input") if isinstance(caps, dict) else None
    supported = image.get("supported") if isinstance(image, dict) else None
    return supported if isinstance(supported, bool) else None


def _first_params(provider: str) -> dict[str, str]:
    if provider == "anthropic":
        return {"limit": "1000"}
    if provider == "gemini":
        return {"pageSize": "1000"}
    return {}


def _parse_page(provider: str, body: dict[str, Any]) -> tuple[list[ListedModel], dict[str, str] | None]:
    """Return the models on one page and the extra query params for the next page, if any."""
    models: list[ListedModel] = []
    if provider == "gemini":
        for item in body.get("models") or []:
            name = _str(item.get("name"))
            if not name:
                continue
            methods = item.get("supportedGenerationMethods")
            models.append(
                ListedModel(
                    model_id=name.removeprefix("models/"),
                    display_name=_str(item.get("displayName")),
                    context_window=_int(item.get("inputTokenLimit")),
                    max_output_tokens=_int(item.get("outputTokenLimit")),
                    chat=("generateContent" in methods) if isinstance(methods, list) else None,
                )
            )
        token = _str(body.get("nextPageToken"))
        return models, ({"pageToken": token} if token else None)

    for item in body.get("data") or []:
        model_id = _str(item.get("id"))
        if not model_id:
            continue
        if provider == "anthropic":
            if item.get("lifecycle") == "retired":
                continue
            models.append(
                ListedModel(
                    model_id=model_id,
                    display_name=_str(item.get("display_name")),
                    context_window=_int(item.get("max_input_tokens")),
                    max_output_tokens=_int(item.get("max_tokens")),
                    chat=None,
                    image_input=_anthropic_image_input(item),
                )
            )
        else:
            models.append(ListedModel(model_id, None, None, None, None))
    if provider == "anthropic" and body.get("has_more") is True:
        last = _str(body.get("last_id"))
        if last:
            return models, {"after_id": last}
    return models, None


async def list_provider_models(
    *,
    provider: str,
    api_key: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ListResult:
    if provider not in _SUPPORTED:
        raise ValueError(f"Unsupported provider: {provider}")
    url = _URLS[provider]
    headers = _list_headers(provider, api_key)
    collected: list[ListedModel] = []
    params = _first_params(provider)
    base = dict(params)
    try:
        async with httpx.AsyncClient(timeout=_CHECK_TIMEOUT, transport=transport) as client:
            for _ in range(_MAX_PAGES):
                response = await client.get(url, headers=headers, params=params)
                status = response.status_code
                if status in (401, 403):
                    raise _Failure("api_key", f"The API key was rejected (HTTP {status})")
                if not 200 <= status < 300:
                    detail = _scrub(_cap(response.text), api_key)
                    raise _Failure("connection", _cap(f"{url} answered HTTP {status}: {detail}"))
                try:
                    body = response.json()
                    if not isinstance(body, dict):
                        raise ValueError("not an object")
                    page, nxt = _parse_page(provider, body)
                except (ValueError, AttributeError, TypeError):
                    raise _Failure("connection", f"{url} returned an unreadable model list") from None
                collected.extend(page)
                if not nxt:
                    break
                params = {**base, **nxt}
    except _Failure as failure:
        return ListResult(False, failure.field, failure.error)
    except httpx.TimeoutException:
        return ListResult(
            False, "connection", f"Could not reach {url}: timed out after {_CHECK_TIMEOUT:.0f}s"
        )
    except _INPUT_ERRORS as exc:
        field, message = _input_failure(exc)
        return ListResult(False, "api_key" if message == _BAD_KEY else "connection", message)
    except httpx.RequestError as exc:
        reason = str(exc).strip() or exc.__class__.__name__
        return ListResult(
            False, "connection", _scrub(_cap(f"Could not reach {url}: {reason}"), api_key)
        )
    except Exception as exc:  # noqa: BLE001 - must never raise for bad input
        _, message = _input_failure(exc)
        return ListResult(False, "connection", message)
    return ListResult(True, None, None, collected)
