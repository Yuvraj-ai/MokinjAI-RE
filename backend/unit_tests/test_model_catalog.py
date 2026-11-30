import httpx
import pytest

from app.services import model_catalog as mc
from app.services.model_catalog import CatalogEntry

PAYLOAD = {
    "data": [
        {
            "id": "openai/gpt-4o-2024-11-20",
            "name": "GPT-4o",
            "context_length": 128000,
            "architecture": {"output_modalities": ["text"]},
            "pricing": {"prompt": "0.0000025", "completion": "0.00001", "input_cache_read": "0.00000125"},
            "top_provider": {"max_completion_tokens": 16384},
        },
        {
            "id": "anthropic/claude-sonnet-5.5",
            "name": "Claude Sonnet 5.5",
            "context_length": 200000,
            "architecture": {"output_modalities": ["text"]},
            "pricing": {"prompt": "0.000003", "completion": "0.000015"},
            "top_provider": {"max_completion_tokens": None},
        },
        {
            "id": "google/gemini-2.5-pro",
            "name": "Gemini 2.5 Pro",
            "context_length": 1048576,
            "architecture": {"output_modalities": ["text", "image"]},
            "pricing": {"prompt": "0", "completion": "0.00001"},
            "top_provider": {"max_completion_tokens": 65536},
        },
        {
            "id": "openai/dall-e",
            "architecture": {"output_modalities": ["image"]},
            "pricing": {},
        },
    ]
}


@pytest.fixture(autouse=True)
def _clear():
    mc.clear_cache()
    yield
    mc.clear_cache()


def _transport(calls, status=200, body=None, content=None):
    def handler(request):
        calls.append(request)
        if content is not None:
            return httpx.Response(status, content=content)
        return httpx.Response(status, json=body if body is not None else PAYLOAD)

    return httpx.MockTransport(handler)


async def test_parses_prices_and_fields():
    cat = await mc.load_openrouter(transport=_transport([]))
    e = cat["openai/gpt-4o-2024-11-20"]
    assert e == CatalogEntry("GPT-4o", 128000, 16384, 2.5, 10.0, 1.25, True)
    s = cat["anthropic/claude-sonnet-5.5"]
    assert s.max_output_tokens is None and s.cache_read_price is None
    g = cat["google/gemini-2.5-pro"]
    assert g.input_price == 0.0 and g.text_output is True
    assert cat["openai/dall-e"].text_output is False
    assert cat["openai/dall-e"].input_price is None


async def test_cache_and_ttl():
    calls = []
    t = [0.0]
    tr = _transport(calls)
    await mc.load_openrouter(transport=tr, now=lambda: t[0])
    t[0] = 86399
    await mc.load_openrouter(transport=tr, now=lambda: t[0])
    assert len(calls) == 1
    t[0] = 86401
    await mc.load_openrouter(transport=tr, now=lambda: t[0])
    assert len(calls) == 2


async def test_no_authorization_header():
    calls = []
    await mc.load_openrouter(transport=_transport(calls))
    assert "authorization" not in calls[0].headers
    assert str(calls[0].url) == "https://openrouter.ai/api/v1/models"


async def test_failures_return_empty_and_retry_after_backoff():
    calls = []
    t = [0.0]
    assert await mc.load_openrouter(transport=_transport(calls, status=500), now=lambda: t[0]) == {}
    assert await mc.load_openrouter(transport=_transport(calls, content=b"nope"), now=lambda: t[0]) == {}
    assert len(calls) == 1  # within backoff
    t[0] = 301
    assert await mc.load_openrouter(transport=_transport(calls, content=b"nope"), now=lambda: t[0]) == {}
    assert len(calls) == 2
    t[0] = 700
    assert await mc.load_openrouter(transport=_transport(calls, body={"x": 1}), now=lambda: t[0]) == {}
    t[0] = 1000
    assert len(await mc.load_openrouter(transport=_transport(calls), now=lambda: t[0])) == 4


async def test_timeout_returns_empty():
    def handler(request):
        raise httpx.ReadTimeout("slow")

    assert await mc.load_openrouter(transport=httpx.MockTransport(handler)) == {}


async def test_matching():
    cat = await mc.load_openrouter(transport=_transport([]))
    assert mc.match_openrouter("openai", "gpt-4o-2024-11-20", cat).name == "GPT-4o"
    assert mc.match_openrouter("anthropic", "claude-sonnet-5-5", cat).name == "Claude Sonnet 5.5"
    assert mc.match_openrouter("anthropic", "claude-sonnet-5-5-20250929", cat).name == "Claude Sonnet 5.5"
    assert mc.match_openrouter("gemini", "gemini-2.5-pro", cat).name == "Gemini 2.5 Pro"
    assert mc.match_openrouter("gemini", "gemini-2.5-pro-2025-06-05", cat).name == "Gemini 2.5 Pro"
    assert mc.match_openrouter("openai", "gemini-2.5-pro", cat) is None
    assert mc.match_openrouter("openai", "claude-sonnet-5-5", cat) is None
    assert mc.match_openrouter("custom", "gpt-4o", cat) is None


def test_langchain_card():
    from app.services.model_profiles import lookup_profile

    known = next(
        (m for m in ("gpt-4o", "gpt-4.1", "gpt-4o-mini") if lookup_profile("openai", m)), None
    )
    assert known
    card = mc.langchain_card("openai", known)
    assert card.context_window and card.input_price is None
    assert mc.langchain_card("openai", "no-such-model-xyz") is None


# --- image input ----------------------------------------------------------------------


def _arch_payload(*architectures):
    data = []
    for i, arch in enumerate(architectures):
        item = {"id": f"openai/m{i}", "pricing": {}}
        if arch is not None:
            item["architecture"] = arch
        data.append(item)
    return {"data": data}


async def test_openrouter_image_input_from_architecture():
    body = _arch_payload(
        {"input_modalities": ["text", "image"]},
        {"input_modalities": ["text"]},
        {"input_modalities": []},
        {"output_modalities": ["text"]},
    )
    cat = await mc.load_openrouter(transport=_transport([], body=body))
    assert [cat[f"openai/m{i}"].image_input for i in range(4)] == [True, False, False, None]


async def test_openrouter_non_list_input_modalities_is_unknown():
    cat = await mc.load_openrouter(
        transport=_transport([], body=_arch_payload({"input_modalities": "image"}))
    )
    assert cat["openai/m0"].image_input is None


@pytest.mark.parametrize(
    "card, expected",
    [
        ({"image_inputs": True}, True),
        ({"image_inputs": False}, False),
        ({"image_inputs": "yes"}, None),
        ({"max_input_tokens": 10}, None),
    ],
)
def test_langchain_card_reads_image_inputs(monkeypatch, card, expected):
    monkeypatch.setattr(mc, "lookup_profile", lambda provider, model_id: card)
    assert mc.langchain_card("openai", "gpt-4o").image_input is expected


def test_existing_catalog_entry_construction_still_works():
    assert CatalogEntry("n", 1, 2, 1.0, 2.0, 3.0, True).image_input is None
