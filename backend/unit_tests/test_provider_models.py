import httpx
import pytest

from app.services.provider_models import ListedModel, list_provider_models

KEY = "sk-secret-key-123"


def _transport(handler):
    return httpx.MockTransport(handler)


async def test_openai_ids_only_with_url_and_header():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "gpt-4o", "created": 1, "owned_by": "x"}]})

    result = await list_provider_models(provider="openai", api_key=KEY, transport=_transport(handler))
    assert result.ok and result.field is None and result.error is None
    assert result.models == [ListedModel("gpt-4o", None, None, None, None)]
    assert str(seen[0].url) == "https://api.openai.com/v1/models"
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"


async def test_anthropic_pagination_and_fields():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "after_id" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "claude-a",
                            "display_name": "Claude A",
                            "max_input_tokens": 200000,
                            "max_tokens": 64000,
                            "lifecycle": "active",
                        }
                    ],
                    "has_more": True,
                    "last_id": "claude-a",
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "claude-b", "display_name": "B", "max_input_tokens": None, "max_tokens": None},
                    {"id": "claude-old", "display_name": "Old", "lifecycle": "retired"},
                ],
                "has_more": False,
                "last_id": "claude-old",
            },
        )

    result = await list_provider_models(provider="anthropic", api_key=KEY, transport=_transport(handler))
    assert result.ok
    assert result.models == [
        ListedModel("claude-a", "Claude A", 200000, 64000, None),
        ListedModel("claude-b", "B", None, None, None),
    ]
    assert len(seen) == 2
    assert seen[0].url.host == "api.anthropic.com" and seen[0].url.path == "/v1/models"
    assert seen[0].url.params["limit"] == "1000"
    assert seen[1].url.params["after_id"] == "claude-a"
    assert seen[0].headers["x-api-key"] == KEY
    assert seen[0].headers["anthropic-version"] == "2023-06-01"


async def test_gemini_pagination_prefix_limits_and_chat():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "pageToken" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-pro",
                            "displayName": "Gemini 2.5 Pro",
                            "inputTokenLimit": 1048576,
                            "outputTokenLimit": 65536,
                            "supportedGenerationMethods": ["generateContent", "countTokens"],
                        }
                    ],
                    "nextPageToken": "tok",
                },
            )
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/text-embedding-004",
                        "displayName": "Embed",
                        "inputTokenLimit": 2048,
                        "outputTokenLimit": 1,
                        "supportedGenerationMethods": ["embedContent"],
                    }
                ]
            },
        )

    result = await list_provider_models(provider="gemini", api_key=KEY, transport=_transport(handler))
    assert result.ok
    assert result.models == [
        ListedModel("gemini-2.5-pro", "Gemini 2.5 Pro", 1048576, 65536, True),
        ListedModel("text-embedding-004", "Embed", 2048, 1, False),
    ]
    assert seen[0].url.host == "generativelanguage.googleapis.com"
    assert seen[0].url.path == "/v1beta/models"
    assert seen[0].url.params["pageSize"] == "1000"
    assert seen[1].url.params["pageToken"] == "tok"
    assert seen[0].headers["x-goog-api-key"] == KEY


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_failure_maps_to_api_key(status):
    result = await list_provider_models(
        provider="openai", api_key=KEY, transport=_transport(lambda r: httpx.Response(status))
    )
    assert not result.ok and result.field == "api_key" and result.models == []


async def test_other_http_error_maps_to_connection():
    result = await list_provider_models(
        provider="openai", api_key=KEY, transport=_transport(lambda r: httpx.Response(500, text="boom"))
    )
    assert not result.ok and result.field == "connection"


async def test_timeout_maps_to_connection():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    result = await list_provider_models(provider="openai", api_key=KEY, transport=_transport(handler))
    assert not result.ok and result.field == "connection"


async def test_key_never_in_error_text():
    def handler(request):
        raise httpx.ConnectError(f"cannot connect with {KEY}", request=request)

    result = await list_provider_models(provider="openai", api_key=KEY, transport=_transport(handler))
    assert result.field == "connection" and KEY not in (result.error or "")

    result = await list_provider_models(
        provider="openai",
        api_key=KEY,
        transport=_transport(lambda r: httpx.Response(500, text=f"bad {KEY}")),
    )
    assert KEY not in (result.error or "")


async def test_bad_key_characters_map_to_api_key():
    result = await list_provider_models(
        provider="openai",
        api_key="bad\u2603key",
        transport=_transport(lambda r: httpx.Response(200, json={"data": []})),
    )
    assert not result.ok and result.field == "api_key"


async def test_invalid_json_maps_to_connection():
    result = await list_provider_models(
        provider="openai", api_key=KEY, transport=_transport(lambda r: httpx.Response(200, text="nope"))
    )
    assert not result.ok and result.field == "connection"


async def test_pagination_capped_at_20_pages():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(
            200,
            json={"data": [{"id": f"m{len(calls)}"}], "has_more": True, "last_id": f"m{len(calls)}"},
        )

    result = await list_provider_models(provider="anthropic", api_key=KEY, transport=_transport(handler))
    assert len(calls) == 20
    assert result.ok and len(result.models) == 20


async def test_unsupported_provider_raises():
    with pytest.raises(ValueError):
        await list_provider_models(provider="custom", api_key=KEY)


# --- image input ----------------------------------------------------------------------


def _anthropic_items(*capabilities):
    items = []
    for i, caps in enumerate(capabilities):
        item = {"id": f"claude-{i}", "lifecycle": "active"}
        if caps != "absent":
            item["capabilities"] = caps
        items.append(item)
    return items


async def _anthropic(items):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": items, "has_more": False})

    return await list_provider_models(provider="anthropic", api_key=KEY, transport=_transport(handler))


async def test_anthropic_reads_image_input_support():
    result = await _anthropic(
        _anthropic_items(
            {"image_input": {"supported": True}}, {"image_input": {"supported": False}}
        )
    )
    assert [m.image_input for m in result.models] == [True, False]


async def test_anthropic_malformed_capabilities_give_unknown_and_never_fail():
    result = await _anthropic(
        _anthropic_items(
            "absent",
            None,
            "x",
            {"image_input": None},
            {"image_input": {"supported": "yes"}},
        )
    )
    assert result.ok
    assert [m.image_input for m in result.models] == [None] * 5


async def test_openai_and_gemini_pages_have_no_image_field():
    def openai(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "gpt-4o"}]})

    def gemini(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/gemini-2.5-pro",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                ]
            },
        )

    first = await list_provider_models(provider="openai", api_key=KEY, transport=_transport(openai))
    second = await list_provider_models(provider="gemini", api_key=KEY, transport=_transport(gemini))
    assert first.models == [ListedModel("gpt-4o", None, None, None, None)]
    assert second.models[0].image_input is None
