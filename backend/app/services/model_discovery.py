"""Merge a provider's own model list with the OpenRouter catalogue and LangChain cards.

Pure functions, no network and no database. Each value group (limits, prices) takes
the first source that has a value and records which source that was.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.services.model_catalog import CatalogEntry, langchain_card, match_openrouter
from app.services.model_inputs import normalise_input_modalities
from app.services.model_profiles import lookup_profile
from app.services.reasoning_levels import levels_from_langchain
from app.services.provider_models import ListedModel

DEFAULT_CONTEXT_WINDOW = 120_000

_NON_CHAT_WORDS = ("embedding", "moderation", "tts", "whisper", "dall-e", "transcribe")

_LIMITS_SOURCE = {"anthropic": "anthropic", "gemini": "google"}
_INPUTS_SOURCE = {"openai": "openai", "anthropic": "anthropic", "gemini": "google"}


@dataclass
class DiscoveredModel:
    model_id: str
    name: str
    context_window: int
    max_output_tokens: int | None
    input_price: float | None
    output_price: float | None
    cache_read_price: float | None
    sources: dict[str, str] = field(default_factory=dict)
    default_window: bool = False
    input_modalities: list[str] = field(default_factory=lambda: ["text"])
    inputs_unconfirmed: bool = False
    reasoning_levels: list[dict] | None = None


def _is_chat(provider: str, listed: ListedModel, router: CatalogEntry | None, card: CatalogEntry | None) -> bool:
    if provider == "gemini":
        return listed.chat is True
    if provider == "openai":
        lowered = listed.model_id.lower()
        if any(word in lowered for word in _NON_CHAT_WORDS):
            return False
        # OpenRouter decides when it knows the model; the LangChain card is the fallback.
        if router is not None:
            return bool(router.text_output)
        return bool(card and card.text_output)
    return True


def discover(
    provider: str, listed: list[ListedModel], catalog: dict[str, CatalogEntry]
) -> list[DiscoveredModel]:
    out: list[DiscoveredModel] = []
    seen: set[str] = set()
    for item in listed:
        if item.model_id in seen:
            continue
        seen.add(item.model_id)
        router = match_openrouter(provider, item.model_id, catalog)
        card = langchain_card(provider, item.model_id)
        if not _is_chat(provider, item, router, card):
            continue

        # Limits: provider list, then OpenRouter, then LangChain. Per value, the first
        # source with a value wins; the group's source names the one that gave the window
        # (or, with no window anywhere, the one that gave the output ceiling).
        window: int | None = None
        window_source: str | None = None
        output: int | None = None
        output_source: str | None = None
        provider_name = _LIMITS_SOURCE.get(provider)
        for source, entry_window, entry_output in (
            (provider_name, item.context_window, item.max_output_tokens),
            ("openrouter", router.context_window if router else None, router.max_output_tokens if router else None),
            ("langchain", card.context_window if card else None, card.max_output_tokens if card else None),
        ):
            if source is None:
                continue
            if window is None and entry_window:
                window, window_source = entry_window, source
            if output is None and entry_output:
                output, output_source = entry_output, source

        sources: dict[str, str] = {}
        default_window = window is None
        if window is None:
            window = DEFAULT_CONTEXT_WINDOW
            if output_source:
                sources["limits"] = output_source
        else:
            sources["limits"] = window_source  # type: ignore[assignment]
        if output is not None and output > window:
            output = None

        input_price = router.input_price if router else None
        output_price = router.output_price if router else None
        cache_price = router.cache_read_price if router else None
        if any(p is not None for p in (input_price, output_price, cache_price)):
            sources["prices"] = "openrouter"

        name = item.display_name or (router.name if router else None) or item.model_id
        # Inputs: provider list, then OpenRouter, then LangChain. The first answer wins and
        # False is an answer; only None falls through. No answer: text only, flagged.
        image: bool | None = None
        for source, answer in (
            (_INPUTS_SOURCE[provider], item.image_input),
            ("openrouter", router.image_input if router else None),
            ("langchain", card.image_input if card else None),
        ):
            if answer is not None:
                image = answer
                sources["inputs"] = source
                break
        # Reasoning levels: LangChain profile data only (no provider list carries them).
        levels = levels_from_langchain(lookup_profile(provider, item.model_id))
        if levels:
            sources["reasoning"] = "langchain"
        out.append(
            DiscoveredModel(
                model_id=item.model_id,
                name=name,
                context_window=window,
                max_output_tokens=output,
                input_price=input_price,
                output_price=output_price,
                cache_read_price=cache_price,
                sources=sources,
                default_window=default_window,
                input_modalities=normalise_input_modalities(["image"] if image else []),
                inputs_unconfirmed=image is None,
                reasoning_levels=levels,
            )
        )
    return out
