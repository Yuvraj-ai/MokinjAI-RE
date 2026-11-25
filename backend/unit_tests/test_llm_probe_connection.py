import asyncio

import httpx

from app.services.llm_probe import check_connection, probe_models


def _transport(handler):
    return httpx.MockTransport(handler)


async def test_openai_ok_uses_models_endpoint():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"data": []})

    result = await check_connection(
        provider="openai", api_key="sk-1", base_url=None, transport=_transport(handler)
    )
    assert result.outcome == "ok" and result.field is None and result.error is None
    assert seen == {"url": "https://api.openai.com/v1/models", "auth": "Bearer sk-1"}


async def test_401_fails_on_api_key_without_leaking_key():
    result = await check_connection(
        provider="openai",
        api_key="sk-secret",
        base_url=None,
        transport=_transport(lambda r: httpx.Response(401, text="bad sk-secret")),
    )
    assert result.outcome == "failed" and result.field == "api_key"
    assert "401" in result.error
    assert "sk-secret" not in result.error


async def test_custom_connect_error_fails_on_base_url():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    result = await check_connection(
        provider="custom",
        api_key="k",
        base_url="https://host.example/v1/chat/completions/",
        transport=_transport(handler),
    )
    assert result.outcome == "failed" and result.field == "base_url"
    assert "https://host.example/v1/models" in result.error


async def test_openai_connect_error_fails_on_connection():
    def handler(request):
        raise httpx.ConnectTimeout("slow", request=request)

    result = await check_connection(
        provider="openai", api_key="k", base_url=None, transport=_transport(handler)
    )
    assert result.outcome == "failed" and result.field == "connection"


async def test_custom_404_and_405_inconclusive():
    for status in (404, 405):
        result = await check_connection(
            provider="custom",
            api_key="k",
            base_url="https://host.example/v1",
            transport=_transport(lambda r, s=status: httpx.Response(s)),
        )
        assert result.outcome == "inconclusive"


async def test_other_status_fails_on_connection():
    result = await check_connection(
        provider="custom",
        api_key="k",
        base_url="https://host.example/v1",
        transport=_transport(lambda r: httpx.Response(500)),
    )
    assert result.outcome == "failed" and result.field == "connection"


async def test_custom_requires_base_url():
    result = await check_connection(provider="custom", api_key="k", base_url=None)
    assert result.outcome == "failed"
    assert result.field == "base_url"
    assert result.error == "A base URL is required"


async def test_anthropic_and_gemini_urls_and_headers():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), dict(request.headers)))
        return httpx.Response(200)

    await check_connection(
        provider="anthropic", api_key="a-key", base_url=None, transport=_transport(handler)
    )
    await check_connection(
        provider="gemini", api_key="g-key", base_url=None, transport=_transport(handler)
    )
    method, url, headers = seen[0]
    assert (method, url) == ("GET", "https://api.anthropic.com/v1/models")
    assert headers["x-api-key"] == "a-key"
    assert headers["anthropic-version"] == "2023-06-01"
    method, url, headers = seen[1]
    assert (method, url) == ("GET", "https://generativelanguage.googleapis.com/v1beta/models")
    assert headers["x-goog-api-key"] == "g-key"


async def test_probe_models_limits_concurrency_and_keeps_order():
    active = 0
    peak = 0

    class Counting(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.02)
            active -= 1
            return httpx.Response(200, json={})

    ids = [f"m{i}" for i in range(10)]
    results = await probe_models(
        provider="openai", api_key="k", base_url=None, model_ids=ids, transport=Counting()
    )
    assert peak == 4
    assert [r.model_id for r in results] == ids
    assert all(r.ok and r.error is None and not r.auth_or_connection for r in results)


async def test_probe_models_error_classification():
    def handler(request):
        model = request.read().decode()
        if "m-401" in model:
            return httpx.Response(401, text="nope")
        if "m-conn" in model:
            raise httpx.ConnectError("refused", request=request)
        if "m-404" in model:
            return httpx.Response(404, text="model not found")
        return httpx.Response(200, json={})

    results = await probe_models(
        provider="openai",
        api_key="k",
        base_url=None,
        model_ids=["m-ok", "m-401", "m-conn", "m-404"],
        transport=_transport(handler),
    )
    ok, unauth, conn, missing = results
    assert ok.ok
    assert not unauth.ok and unauth.auth_or_connection and "401" in unauth.error
    assert not conn.ok and conn.auth_or_connection
    assert not missing.ok and not missing.auth_or_connection
    assert "404" in missing.error


async def test_custom_list_url_strips_chat_completions_and_slash():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200)

    for base in ("https://x.test/v1/", "https://x.test/v1/chat/completions"):
        await check_connection(
            provider="custom", api_key="k", base_url=base, transport=_transport(handler)
        )
    assert seen == ["https://x.test/v1/models"] * 2


async def test_probe_models_error_never_leaks_key_and_is_capped():
    def handler(request):
        return httpx.Response(401, text="bad key sk-secret " + "x" * 900)

    result = await probe_models(
        provider="openai",
        api_key="sk-secret",
        base_url=None,
        model_ids=["m"],
        transport=_transport(handler),
    )
    assert "sk-secret" not in result[0].error
    assert len(result[0].error) < 560
