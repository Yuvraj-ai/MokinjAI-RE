import pytest

from app.services.custom_mcp import public_https_url


@pytest.mark.parametrize("url", [
    "http://example.com/mcp", "https://user:secret@example.com/mcp",
    "https://127.0.0.1/mcp", "https://[::ffff:127.0.0.1]/mcp",
    "https://example.com/mcp#token", "https://example.com:bad/mcp",
])
def test_unsafe_endpoint_is_rejected(url):
    with pytest.raises(ValueError):
        public_https_url(url)


def test_public_https_endpoint():
    assert str(public_https_url("https://example.com/mcp")) == "https://example.com/mcp"


async def test_public_network_rejects_private_dns_before_connecting(monkeypatch):
    import asyncio
    import socket
    import httpcore
    from app.services.custom_mcp import PublicNetwork

    async def resolve(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.2.3.4", 443))]

    async def open_socket(*args, **kwargs):
        pytest.fail("Attempted to open a socket to a private address")

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", open_socket)
    with pytest.raises(httpcore.ConnectError, match="public addresses"):
        await PublicNetwork().connect_tcp("connector.example.com", 443)


def mcp_result(request_body):
    method = request_body["method"]
    if method == "initialize":
        return {
            "protocolVersion": request_body["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "Fixture", "version": "1"},
        }
    if method == "tools/list":
        return {"tools": [{
            "name": "fixture_tool", "description": "Returns one value",
            "inputSchema": {"type": "object", "properties": {}},
        }]}
    if method == "tools/call":
        return {"content": [{"type": "text", "text": "It works"}]}
    pytest.fail(f"Unexpected method {method}")


@pytest.fixture
def mock_mcp(monkeypatch):
    import json
    from urllib.parse import parse_qs
    import httpx
    from app.services import custom_mcp, custom_mcp_oauth

    access = []
    exchanges = []
    registrations = []
    authorization = "https://auth.example.com"
    server = "https://service.example.com/mcp"
    resource_metadata = "https://service.example.com/.well-known/oauth-protected-resource/mcp"

    def transport(request):
        endpoint = str(request.url)
        if endpoint == resource_metadata:
            return httpx.Response(200, json={"resource": server, "authorization_servers": [authorization]})
        if request.url.path.endswith(("oauth-authorization-server", "custom-metadata")):
            return httpx.Response(200, json={
                "issuer": authorization, "authorization_endpoint": authorization + "/authorize",
                "token_endpoint": authorization + "/token", "registration_endpoint": authorization + "/register",
                "code_challenge_methods_supported": ["S256"],
            })
        if endpoint == authorization + "/register":
            registrations.append(json.loads(request.content))
            return httpx.Response(201, json={
                **registrations[-1], "client_id": "fixture-client", "token_endpoint_auth_method": "none",
            })
        if endpoint in (authorization + "/token", authorization + "/exchange"):
            exchanges.append(parse_qs(request.content.decode()))
            return httpx.Response(200, json={
                "access_token": "personal-token", "refresh_token": "refresh-fixture", "token_type": "Bearer",
                "expires_in": 3600,
            })
        if endpoint == authorization + "/revoke":
            assert parse_qs(request.content.decode())["token"] == ["refresh-fixture"]
            return httpx.Response(200)
        assert endpoint == server
        authorization_header = request.headers.get("Authorization")
        if not authorization_header:
            return httpx.Response(401, headers={"WWW-Authenticate": f'Bearer resource_metadata="{resource_metadata}"'})
        access.append(authorization_header)
        if request.method in ("GET", "DELETE"):
            return httpx.Response(405)
        body = json.loads(request.content)
        if "id" not in body:
            return httpx.Response(202)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": mcp_result(body)})

    def factory(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(transport), **kwargs)

    monkeypatch.setattr(custom_mcp, "public_client", factory)
    monkeypatch.setattr(custom_mcp_oauth, "public_client", factory)
    return access, exchanges, registrations


async def test_workspace_custom_connector_uses_langchain_tools(
    client, test_workspace, auth_headers, db_session, mock_mcp,
):
    from app.models.connector import ConnectorInstance
    from app.services.connector_runtime import load_connector_tools

    path = f"/api/workspaces/{test_workspace.id}/connectors"
    payload = {
        "connector_type": "custom_mcp", "name": "My server", "auth_secret": "workspace-fixture-key",
        "config": {"url": "https://service.example.com/mcp", "auth_type": "api_key", "use_in_chats": True},
    }
    assert (await client.post(path, headers=auth_headers, json=payload)).status_code == 400
    created = await client.post(path, headers=auth_headers, json={**payload, "trust_server": True})
    assert created.status_code == 201, created.text
    assert "workspace-fixture-key" not in created.text
    assert "chat_user_ids" not in created.text
    connector_id = created.json()["id"]
    tested = await client.post(f"{path}/{connector_id}/test", headers=auth_headers)
    assert tested.json()["status"] == "enabled", tested.text
    assert tested.json()["tools"] == ["fixture_tool"]
    options = await client.get(f"/api/workspaces/{test_workspace.id}/agents/options", headers=auth_headers)
    assert any(item["id"] == connector_id for item in options.json()["connectors"])
    row = await db_session.get(ConnectorInstance, connector_id)
    tools, failed = await load_connector_tools([row])
    assert not failed
    await tools[0].ainvoke({})
    assert set(mock_mcp[0]) == {"Bearer workspace-fixture-key"}

    # A stored credential cannot be sent to a replacement URL by leaving the key blank.
    changed = {"name": payload["name"], "trust_server": True, "config": {
        "url": "https://other.example.com/mcp", "auth_type": "api_key",
    }}
    assert (await client.put(f"{path}/{connector_id}", headers=auth_headers, json=changed)).status_code == 400


@pytest.mark.parametrize("manual", [False, True], ids=["auto-register", "registered-client"])
async def test_oauth_browser_handoff_uses_sdk_and_personal_grant(
    client, test_workspace, test_user, auth_headers, viewer_headers, db_session, mock_mcp, monkeypatch, manual,
):
    import asyncio
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlsplit
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.models.connector import ConnectorGrant, ConnectorInstance
    from app.routers import connectors as routes
    from app.services import custom_mcp_oauth
    from app.services.connector_runtime import load_connector_tools
    from app.services.agent_runtime import build_tools
    from unit_tests.test_agent_degraded_build import _validated

    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr(routes, "async_session", sessions)
    monkeypatch.setattr(custom_mcp_oauth, "async_session", sessions)

    # A different workspace editor may see the connector, but cannot finish this grant.
    from app.models.workspace import WorkspaceMember
    from sqlalchemy import select
    member = await db_session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == test_workspace.id, WorkspaceMember.user_id != test_user.id,
    ))
    member.role = "editor"
    await db_session.commit()

    path = f"/api/workspaces/{test_workspace.id}/connectors"
    config = {"url": "https://service.example.com/mcp", "auth_type": "oauth", "use_in_chats": True}
    if manual:
        config.update(
            oauth_client="manual", client_id="manual-client", client_auth_method="client_secret_post",
            issuer_url="https://auth.example.com", metadata_url="https://auth.example.com/custom-metadata",
            authorization_url="https://auth.example.com/consent", token_url="https://auth.example.com/exchange",
            revocation_url="https://auth.example.com/revoke",
        )
    created = await client.post(path, headers=auth_headers, json={
        "connector_type": "custom_mcp", "name": "Personal MCP", "trust_server": True,
        "auth_secret": "manual-secret" if manual else "", "config": config,
    })
    assert created.status_code == 201, created.text
    connector_id = created.json()["id"]

    url_ready = asyncio.Future()
    set_state = routes.set_flow_state

    async def announce(key, flow_id, url):
        state = await set_state(key, flow_id, url)
        url_ready.set_result(url)
        return state

    monkeypatch.setattr(routes, "set_flow_state", announce)
    stream = asyncio.create_task(client.post(f"{path}/{connector_id}/oauth/start", headers=auth_headers))
    try:
        done, _ = await asyncio.wait({stream, url_ready}, timeout=10, return_when=asyncio.FIRST_COMPLETED)
        assert url_ready in done, (await stream).text if stream in done else "OAuth redirect timed out"
        url = urlsplit(url_ready.result())
        assert url.path == ("/consent" if manual else "/authorize")
        query = parse_qs(url.query)
        assert query["code_challenge_method"] == ["S256"]
        assert query["resource"] == ["https://service.example.com/mcp"]
        callback = {"code": "provider-code", "state": query["state"][0]}
        assert (await client.post(f"{path}/oauth/callback", headers=viewer_headers, json=callback)).status_code == 400
        assert (await client.post(f"{path}/oauth/callback", headers=auth_headers, json=callback)).status_code == 200
        assert (await client.post(f"{path}/oauth/callback", headers=auth_headers, json=callback)).status_code == 400
        response = await asyncio.wait_for(stream, 10)
        assert '"oauth_connected": true' in response.text, response.text
    finally:
        if not stream.done():
            stream.cancel()
            await asyncio.gather(stream, return_exceptions=True)

    access, exchanges, registrations = mock_mcp
    assert len(registrations) == (0 if manual else 1)
    if manual:
        assert exchanges[0]["client_secret"] == ["manual-secret"]
    verifier = exchanges[0]["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert query["code_challenge"] == [challenge]
    assert set(access) == {"Bearer personal-token"}
    row = await db_session.get(ConnectorInstance, connector_id)
    grant = await db_session.get(ConnectorGrant, (connector_id, test_user.id))
    assert b"personal-token" not in grant.credentials
    assert (await load_connector_tools([row])) == ([], ["Personal MCP"])

    outsider = await client.get(f"{path}/{connector_id}", headers=viewer_headers)
    assert outsider.json()["oauth_connected"] is False
    assert outsider.json()["tools"] == []
    owner = await client.get(f"{path}/{connector_id}", headers=auth_headers)
    assert owner.json()["tools"] == ["fixture_tool"]

    # The personal opt-in supplies tools even when the agent has no attachment.
    chat_tools = await build_tools(db_session, test_workspace.id, _validated(), None, depth=0, actor_id=test_user.id)
    assert [tool.name for tool in chat_tools] == ["fixture_tool"]
    # Workspace API runs never borrow the account that authorized the connector.
    api_tools = await build_tools(db_session, test_workspace.id, _validated(connectors=[row]), None, depth=0)
    assert api_tools == []

    grant_store = custom_mcp_oauth.GrantStorage(connector_id, test_user.id, grant.credentials)
    grant_store.data["expires"] = 1
    grant.credentials = grant_store.encrypt()
    await db_session.commit()
    retested = await client.post(f"{path}/{connector_id}/test", headers=auth_headers)
    assert retested.json()["tools"] == ["fixture_tool"], retested.text
    assert exchanges[-1]["grant_type"] == ["refresh_token"]

    disconnected = await client.delete(f"{path}/{connector_id}/oauth", headers=auth_headers)
    assert disconnected.json() == {"success": True, "revoked": manual}
    owner = await client.get(f"{path}/{connector_id}", headers=auth_headers)
    assert owner.json()["oauth_connected"] is False
    assert outsider.json()["config"]["use_in_chats"] is False
