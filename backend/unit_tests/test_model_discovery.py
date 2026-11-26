"""Merging provider lists, OpenRouter and LangChain cards into discovered models."""

from app.services.model_catalog import CatalogEntry
from app.services.model_discovery import DEFAULT_CONTEXT_WINDOW, discover
from app.services.provider_models import ListedModel


def _entry(**kw):
    base = dict(
        name=None, context_window=None, max_output_tokens=None,
        input_price=None, output_price=None, cache_read_price=None, text_output=True,
    )
    base.update(kw)
    return CatalogEntry(**base)


def _listed(model_id, **kw):
    base = dict(display_name=None, context_window=None, max_output_tokens=None, chat=None)
    base.update(kw)
    return ListedModel(model_id=model_id, **base)


def test_provider_limits_win_then_openrouter_prices_and_name():
    catalog = {
        "anthropic/claude-x": _entry(
            name="Anthropic: Claude X", context_window=111, max_output_tokens=222,
            input_price=3.0, output_price=15.0, cache_read_price=0.3,
        )
    }
    listed = [_listed("claude-x", display_name="Claude X", context_window=200000, max_output_tokens=64000)]
    [m] = discover("anthropic", listed, catalog)
    assert (m.context_window, m.max_output_tokens) == (200000, 64000)
    assert (m.input_price, m.output_price, m.cache_read_price) == (3.0, 15.0, 0.3)
    assert m.sources == {"limits": "anthropic", "prices": "openrouter"}
    assert m.name == "Claude X"
    assert m.default_window is False


def test_gemini_limits_source_is_google():
    [m] = discover("gemini", [_listed("gem-x", context_window=1000, chat=True)], {})
    assert m.sources == {"limits": "google"}


def test_openrouter_limits_when_provider_has_none_and_name_falls_back():
    catalog = {"anthropic/claude-x": _entry(name="OR Name", context_window=150000, max_output_tokens=8000)}
    [m] = discover("anthropic", [_listed("claude-x")], catalog)
    assert (m.context_window, m.max_output_tokens) == (150000, 8000)
    assert m.sources["limits"] == "openrouter"
    assert m.name == "OR Name"


def test_langchain_limits_when_openrouter_empty_and_no_prices():
    # gpt-4o-mini has a LangChain card; OpenRouter returned nothing.
    [m] = discover("openai", [_listed("gpt-4o-mini")], {})
    assert m.sources == {"limits": "langchain"}
    assert m.input_price is None and m.output_price is None and m.cache_read_price is None
    assert "prices" not in m.sources
    assert m.name == "gpt-4o-mini"


def test_openai_non_text_models_are_filtered():
    catalog = {
        "openai/chat-one": _entry(context_window=1000, text_output=True),
        "openai/image-one": _entry(context_window=1000, text_output=False),
    }
    listed = [_listed("chat-one"), _listed("image-one"), _listed("unknown-thing")]
    assert [m.model_id for m in discover("openai", listed, catalog)] == ["chat-one"]


def test_gemini_non_chat_models_are_filtered():
    listed = [
        _listed("gem-chat", context_window=10, chat=True),
        _listed("gem-embed", context_window=10, chat=False),
    ]
    assert [m.model_id for m in discover("gemini", listed, {})] == ["gem-chat"]


def test_anthropic_keeps_every_listed_model():
    listed = [_listed("claude-a"), _listed("claude-b")]
    assert len(discover("anthropic", listed, {})) == 2


def test_missing_window_gets_default_and_flag():
    [m] = discover("anthropic", [_listed("claude-unknown-zz")], {})
    assert m.context_window == DEFAULT_CONTEXT_WINDOW == 120_000
    assert m.default_window is True
    assert m.sources == {}


def test_missing_window_with_output_ceiling_names_that_source():
    [m] = discover("anthropic", [_listed("claude-unknown-zz", max_output_tokens=4096)], {})
    assert m.default_window is True
    assert m.max_output_tokens == 4096
    assert m.sources == {"limits": "anthropic"}


def test_output_ceiling_above_window_is_dropped():
    [m] = discover("anthropic", [_listed("claude-zz", context_window=1000, max_output_tokens=5000)], {})
    assert m.max_output_tokens is None


def test_duplicate_listed_ids_keep_the_first():
    listed = [_listed("m", context_window=100), _listed("m", context_window=200)]
    found = discover("anthropic", listed, {})
    assert [(d.model_id, d.context_window) for d in found] == [("m", 100)]


def test_openai_openrouter_text_output_false_beats_langchain_card(monkeypatch):
    import app.services.model_discovery as md

    monkeypatch.setattr(md, "langchain_card", lambda p, m: _entry(context_window=1000, text_output=True))
    catalog = {"openai/odd-one": _entry(context_window=1000, text_output=False)}
    assert discover("openai", [_listed("odd-one")], catalog) == []


def test_openai_langchain_card_used_when_openrouter_has_no_entry(monkeypatch):
    import app.services.model_discovery as md

    monkeypatch.setattr(md, "langchain_card", lambda p, m: _entry(context_window=1000, text_output=True))
    assert [m.model_id for m in discover("openai", [_listed("odd-two")], {})] == ["odd-two"]


def test_openai_embedding_and_other_non_chat_ids_are_always_dropped(monkeypatch):
    import app.services.model_discovery as md

    monkeypatch.setattr(md, "langchain_card", lambda p, m: _entry(context_window=1000, text_output=True))
    ids = ["text-embedding-3-small", "omni-moderation-latest", "gpt-4o-mini-TTS", "whisper-1", "dall-e-3", "gpt-4o-transcribe"]
    catalog = {f"openai/{i}": _entry(context_window=1000, text_output=True) for i in ids}
    assert discover("openai", [_listed(i) for i in ids], catalog) == []
    assert discover("openai", [_listed("text-embedding-3-small")], {}) == []


def test_openai_normal_gpt_id_is_kept():
    catalog = {"openai/gpt-4o": _entry(context_window=128000, text_output=True)}
    assert [m.model_id for m in discover("openai", [_listed("gpt-4o")], catalog)] == ["gpt-4o"]
