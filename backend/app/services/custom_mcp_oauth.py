"""Mokinjay's browser handoff and encrypted storage for the MCP SDK OAuth client."""

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp.client.auth import OAuthClientProvider, OAuthFlowError
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    issuers_match,
)
from mcp.shared.auth import (
    OAuthClientInformationFull, OAuthClientMetadata, OAuthMetadata, OAuthToken, ProtectedResourceMetadata,
)
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.crypto import decrypt_api_key, encrypt_api_key
from app.database import async_session
from app.models.connector import ConnectorGrant
from app.services.custom_mcp import CustomMCPConfig, public_https_url, public_client

FLOW_SECONDS = 180


def _redact_sdk_exception(record):
    # SDK validation tracebacks may contain provider-issued client secrets or tokens.
    record.exc_info = None
    record.exc_text = None
    return True


logging.getLogger("mcp.client.auth.oauth2").addFilter(_redact_sdk_exception)


def redirect_uri() -> str:
    return get_settings().FRONTEND_URL.rstrip("/") + "/connectors/mcp-callback"


class GrantStorage:
    def __init__(self, connector_id: str, user_id: str, credentials: bytes | None = None):
        self.key = (connector_id, user_id)
        self.snapshot = credentials
        self.persistent = credentials is not None
        self.data = json.loads(decrypt_api_key(credentials)) if credentials else {}

    async def get_tokens(self):
        if not self.data.get("tokens"):
            return None
        token = OAuthToken.model_validate(self.data["tokens"])
        if self.data.get("expires"):
            token.expires_in = max(0, int(self.data["expires"] - time.time()))
        return token

    async def set_tokens(self, tokens: OAuthToken):
        previous = self.data.get("tokens", {})
        if self.persistent and not tokens.refresh_token:
            tokens.refresh_token = previous.get("refresh_token")
        self.data["tokens"] = tokens.model_dump(mode="json")
        self.data["expires"] = time.time() + tokens.expires_in if tokens.expires_in is not None else None
        if self.persistent:
            async with async_session() as db:
                await self.save(db)
                await db.commit()

    async def save(self, db):
        encrypted = self.encrypt()
        result = await db.execute(
            update(ConnectorGrant)
            .where(
                ConnectorGrant.connector_id == self.key[0],
                ConnectorGrant.user_id == self.key[1],
                ConnectorGrant.credentials == self.snapshot,
            )
            .values(credentials=encrypted)
        )
        if result.rowcount:
            self.snapshot = encrypted

    async def get_client_info(self):
        if self.data.get("client"):
            return OAuthClientInformationFull.model_validate(self.data["client"])
        return None

    async def set_client_info(self, client_info: OAuthClientInformationFull):
        self.data["client"] = client_info.model_dump(mode="json")

    def encrypt(self) -> bytes:
        return encrypt_api_key(json.dumps(self.data))


class ConnectorOAuth(OAuthClientProvider):
    def __init__(self, settings: CustomMCPConfig, storage: GrantStorage, **handlers):
        super().__init__(
            settings.url,
            OAuthClientMetadata(
                client_name="Mokinjay",
                redirect_uris=[redirect_uri()],
                grant_types=["authorization_code", "refresh_token"],
                token_endpoint_auth_method="none",
            ),
            storage,
            timeout=FLOW_SECONDS,
            **handlers,
        )
        self.settings = settings
        self.storage = storage
        self.interactive = bool(handlers)
        if settings.issuer_url:
            self.context.auth_server_url = settings.issuer_url
        if storage.data.get("server"):
            self.context.oauth_metadata = OAuthMetadata.model_validate(storage.data["server"])
        if storage.data.get("resource"):
            self.context.protected_resource_metadata = ProtectedResourceMetadata.model_validate(storage.data["resource"])

    async def _initialize(self):
        await super()._initialize()
        self.context.token_expiry_time = self.storage.data.get("expires")

    def _select_authorization_server(self, advertised):
        issuer = self.settings.issuer_url
        if issuer:
            if not any(issuers_match(issuer, value) for value in advertised):
                raise OAuthFlowError("The configured issuer isn't advertised by this MCP server.")
            return issuer
        return super()._select_authorization_server(advertised)

    async def _auth_flow(self, request):
        flow = super()._auth_flow(request)
        try:
            outgoing = await anext(flow)
            while True:
                if self.interactive:
                    outgoing, metadata = self._metadata_request(outgoing)
                    if outgoing is not request and outgoing.method == "POST" and not self.context.oauth_metadata:
                        raise OAuthFlowError("OAuth discovery failed. Check the issuer or enter the endpoints.")
                else:
                    metadata = False
                    if outgoing is not request and (
                        outgoing.method != "POST" or str(outgoing.url) != self._get_token_endpoint()
                        or not self.context.oauth_metadata
                    ):
                        raise OAuthFlowError("Sign in to this connector again.")
                response = yield outgoing
                if metadata:
                    response = self._apply_overrides(response)
                    if response.is_success:
                        self.storage.data["server"] = response.json()
                if outgoing is not request and response.is_error:
                    # OAuth SDK errors can include the remote response body.
                    response = httpx.Response(response.status_code, request=outgoing)
                elif outgoing is not request and response.is_redirect:
                    response = httpx.Response(400, request=outgoing)
                outgoing = await flow.asend(response)
        except StopAsyncIteration:
            return
        finally:
            await flow.aclose()

    def _metadata_request(self, request):
        candidates = build_oauth_authorization_server_metadata_discovery_urls(
            self.context.auth_server_url, self.context.server_url
        )
        metadata = request.method == "GET" and str(request.url) in candidates
        if metadata and self.settings.metadata_url:
            return httpx.Request("GET", self.settings.metadata_url, headers=request.headers), True
        return request, metadata

    def _apply_overrides(self, response):
        if response.is_success:
            data = response.json()
        elif response.status_code == 404 and self.settings.authorization_url and self.settings.token_url:
            # Explicit endpoint configuration can be used with providers that have no discovery.
            data = {"issuer": self._expected_issuer(), "code_challenge_methods_supported": ["S256"]}
        else:
            return response
        for field, value in {
            "authorization_endpoint": self.settings.authorization_url,
            "token_endpoint": self.settings.token_url,
            "revocation_endpoint": self.settings.revocation_url,
            "registration_endpoint": self.settings.registration_url,
        }.items():
            if value:
                data[field] = value
            if data.get(field):
                public_https_url(data[field])
        if "S256" not in (data.get("code_challenge_methods_supported") or []):
            raise OAuthFlowError("The authorization server must advertise S256 PKCE.")
        metadata = OAuthMetadata.model_validate(data)
        return httpx.Response(200, json=metadata.model_dump(mode="json", exclude_none=True), request=response.request)

    async def _perform_authorization(self):
        if not self.interactive or not self.context.oauth_metadata:
            raise OAuthFlowError("OAuth discovery failed. Verify the issuer and endpoints, then try again.")
        if self.context.protected_resource_metadata:
            self.storage.data["resource"] = self.context.protected_resource_metadata.model_dump(mode="json")
        return await super()._perform_authorization()


async def open_flow(connector_id: str, user_id: str, flow_id: str):
    async with async_session() as db:
        fields = dict(flow_id=flow_id, callback=None, expires_at=datetime.now(timezone.utc) + timedelta(seconds=FLOW_SECONDS))
        await db.execute(
            insert(ConnectorGrant)
            .values(connector_id=connector_id, user_id=user_id, **fields)
            .on_conflict_do_update(index_elements=["connector_id", "user_id"], set_=fields)
        )
        await db.commit()


async def set_flow_state(key: tuple[str, str], flow_id: str, authorization_url: str) -> str:
    parts = urlsplit(authorization_url)
    public_https_url(authorization_url.split("?", 1)[0])
    state = parse_qs(parts.query)["state"][0]
    async with async_session() as db:
        result = await db.execute(
            update(ConnectorGrant)
            .where(
                ConnectorGrant.connector_id == key[0], ConnectorGrant.user_id == key[1],
                ConnectorGrant.flow_id == flow_id,
            )
            .values(flow_id=state)
        )
        await db.commit()
        if not result.rowcount:
            raise OAuthFlowError("This sign-in attempt was replaced.")
    return state


async def await_callback(key: tuple[str, str], state: str):
    async with asyncio.timeout(FLOW_SECONDS):
        while True:
            async with async_session() as db:
                row = await db.get(ConnectorGrant, key)
                if row is None or row.flow_id != state:
                    raise OAuthFlowError("This sign-in attempt was replaced.")
                if row.callback:
                    callback = json.loads(decrypt_api_key(row.callback))
                    if callback["error"]:
                        raise OAuthFlowError("Authorization was declined.")
                    return callback["code"], state
            await asyncio.sleep(1)


async def complete_flow(db, key: tuple[str, str], state: str, credentials: bytes):
    result = await db.execute(
        update(ConnectorGrant)
        .where(
            ConnectorGrant.connector_id == key[0], ConnectorGrant.user_id == key[1],
            ConnectorGrant.flow_id == state,
        )
        .values(credentials=credentials, callback=None, flow_id=None, expires_at=None)
    )
    if not result.rowcount:
        raise OAuthFlowError("This sign-in attempt was replaced.")

async def revoke_grant(settings, storage) -> bool:
    auth = ConnectorOAuth(settings, storage)
    metadata = auth.context.oauth_metadata
    if not metadata or not metadata.revocation_endpoint:
        return False
    tokens = await storage.get_tokens()
    auth.context.client_info = await storage.get_client_info()
    token = tokens.refresh_token or tokens.access_token
    data, headers = auth.context.prepare_token_auth(
        {"token": token, "token_type_hint": "refresh_token" if tokens.refresh_token else "access_token"},
        {"Content-Type": "application/x-www-form-urlencoded"},
    )
    async with public_client() as client:
        response = await client.post(str(metadata.revocation_endpoint), data=data, headers=headers)
        response.raise_for_status()
    return True
