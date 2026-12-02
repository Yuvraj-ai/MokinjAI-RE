"""Model catalogue: OpenRouter's public model list plus LangChain cards as fallback.

No API key is ever sent to OpenRouter. Any failure yields an empty catalogue.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from app.services.model_profiles import lookup_profile

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
TIMEOUT_S = 30.0
CACHE_TTL_S = 24 * 60 * 60
FAILURE_BACKOFF_S = 5 * 60

_PREFIX = {"openai": "openai/", "anthropic": "anthropic/", "gemini": "google/"}
_DATE_SUFFIX = re.compile(r"-(\d{8}|\d{4}-\d{2}-\d{2})$")


@dataclass(frozen=True)
class CatalogEntry:
    name: str | None
    context_window: int | None
    max_output_tokens: int | None
    input_price: float | None
    output_price: float | None
    cache_read_price: float | None
    text_output: bool | None
    image_input: bool | None = None
    # Whether OpenRouter lists `reasoning` among the model's supported parameters.
    reasoning: bool = False


_cache: dict[str, CatalogEntry] | None = None
_expires_at: float = 0.0
_lock: asyncio.Lock | None = None
_lock_loop: asyncio.AbstractEventLoop | None = None


def clear_cache() -> None:
    global _cache, _expires_at, _lock, _lock_loop
    _cache = None
    _expires_at = 0.0
    _lock = None
    _lock_loop = None


def _get_lock() -> asyncio.Lock:
    global _lock, _lock_loop
    loop = asyncio.get_running_loop()
    if _lock is None or _lock_loop is not loop:
        _lock = asyncio.Lock()
        _lock_loop = loop
    return _lock


def _price(pricing: dict[str, Any], key: str) -> float | None:
    raw = pricing.get(key)
    if raw is None:
        return None
    try:
        return float(raw) * 1_000_000
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _parse(payload: Any) -> dict[str, CatalogEntry]:
    items = payload["data"]
    if not isinstance(items, list):
        raise ValueError("data is not a list")
    out: dict[str, CatalogEntry] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
        arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
        top = item.get("top_provider") if isinstance(item.get("top_provider"), dict) else {}
        modalities = arch.get("output_modalities")
        inputs = arch.get("input_modalities")
        out[item["id"]] = CatalogEntry(
            name=item.get("name") if isinstance(item.get("name"), str) else None,
            context_window=_int(item.get("context_length")),
            max_output_tokens=_int(top.get("max_completion_tokens")),
            input_price=_price(pricing, "prompt"),
            output_price=_price(pricing, "completion"),
            cache_read_price=_price(pricing, "input_cache_read"),
            text_output=("text" in modalities) if isinstance(modalities, list) else None,
            image_input=("image" in inputs) if isinstance(inputs, list) else None,
            reasoning="reasoning" in (item.get("supported_parameters") or []),
        )
    return out


async def load_openrouter(
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    now: Callable[[], float] = time.monotonic,
) -> dict[str, CatalogEntry]:
    global _cache, _expires_at
    if _cache is not None and now() < _expires_at:
        return _cache
    async with _get_lock():
        if _cache is not None and now() < _expires_at:
            return _cache
        try:
            async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT_S) as client:
                resp = await client.get(OPENROUTER_URL)
                resp.raise_for_status()
                catalog = _parse(resp.json())
            ttl = CACHE_TTL_S
        except Exception as exc:  # noqa: BLE001 - any failure degrades to an empty catalogue
            logger.warning("OpenRouter model list unavailable: %s", exc.__class__.__name__)
            catalog = {}
            ttl = FAILURE_BACKOFF_S
        _cache = catalog
        _expires_at = now() + ttl
        return catalog


def match_openrouter(
    provider: str, model_id: str, catalog: dict[str, CatalogEntry]
) -> CatalogEntry | None:
    prefix = _PREFIX.get(provider)
    if prefix is None or not catalog:
        return None
    by_id: dict[str, CatalogEntry] = {}
    for key, entry in catalog.items():
        if not key.startswith(prefix):
            continue
        bare = key[len(prefix):]
        if provider == "anthropic":
            bare = bare.replace(".", "-")
        by_id.setdefault(bare, entry)
    if model_id in by_id:
        return by_id[model_id]
    stripped = _DATE_SUFFIX.sub("", model_id)
    if stripped != model_id:
        return by_id.get(stripped)
    return None


def langchain_card(provider: str, model_id: str) -> CatalogEntry | None:
    card = lookup_profile(provider, model_id)
    if not card:
        return None
    text = card.get("text_outputs")
    image = card.get("image_inputs")
    return CatalogEntry(
        name=card.get("name"),
        context_window=card.get("max_input_tokens"),
        max_output_tokens=card.get("max_output_tokens"),
        input_price=None,
        output_price=None,
        cache_read_price=None,
        text_output=text if isinstance(text, bool) else None,
        image_input=image if isinstance(image, bool) else None,
    )
