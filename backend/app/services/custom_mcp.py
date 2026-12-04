"""Configuration and outbound HTTP policy for user-supplied MCP servers."""

import asyncio
import ipaddress
import re
import socket
from typing import Literal

import httpcore
import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def public_https_url(value: str) -> httpx.URL:
    try:
        url = httpx.URL(value)
        if (
            url.scheme != "https" or not url.host or url.userinfo or url.fragment
            or url.query or url.port == 0 or "%" in url.host
        ):
            raise ValueError
        host = url.host.rstrip(".").lower()
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if "." not in host or host.endswith((".localhost", ".local", ".internal")):
                raise ValueError from None
        else:
            if not _public_ip(host):
                raise ValueError
    except (httpx.InvalidURL, ValueError):
        raise ValueError("Enter a public HTTPS URL without credentials, query or fragment.") from None
    return url


class PublicNetwork(httpcore.AnyIOBackend):
    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(timeout):
            replies = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            addresses = list(dict.fromkeys(reply[4][0] for reply in replies))
            if not addresses or not all(_public_ip(address) for address in addresses):
                raise httpcore.ConnectError("MCP endpoints must resolve to public addresses.")
            for address in addresses:
                try:
                    # Dial the checked address. HTTP core keeps the original TLS hostname.
                    return await super().connect_tcp(address, port, timeout, local_address, socket_options)
                except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                    failure = exc
            raise failure


class PublicTransport(httpx.AsyncHTTPTransport):
    def __init__(self):
        super().__init__(trust_env=False)
        self._pool._network_backend = PublicNetwork()

    async def handle_async_request(self, request):
        try:
            public_https_url(str(request.url))
        except ValueError as exc:
            raise httpx.ConnectError(str(exc), request=request) from None
        return await super().handle_async_request(request)


def public_client(*, headers=None, timeout=None, auth=None):
    return httpx.AsyncClient(
        transport=PublicTransport(), trust_env=False, follow_redirects=False,
        headers=headers, timeout=timeout if timeout is not None else httpx.Timeout(10), auth=auth,
    )


class CustomMCPConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    url: str = Field(max_length=2048)
    description: str = Field("", max_length=500)
    auth_type: Literal["none", "api_key", "oauth"]
    api_key_header: str = Field("Authorization", max_length=64)
    issuer_url: str = Field("", max_length=2048)
    metadata_url: str = Field("", max_length=2048)
    authorization_url: str = Field("", max_length=2048)
    token_url: str = Field("", max_length=2048)
    revocation_url: str = Field("", max_length=2048)
    registration_url: str = Field("", max_length=2048)
    oauth_client: Literal["automatic", "manual"] = "automatic"
    client_id: str = Field("", max_length=512)
    client_auth_method: Literal["none", "client_secret_basic", "client_secret_post"] = "none"
    pkce: Literal[True] = True
    use_in_chats: bool = False

    @field_validator(
        "url", "issuer_url", "metadata_url", "authorization_url",
        "token_url", "revocation_url", "registration_url",
    )
    @classmethod
    def validate_url(cls, value: str) -> str:
        return str(public_https_url(value)) if value else ""

    @model_validator(mode="after")
    def validate_settings(self):
        if not self.url:
            raise ValueError("Server URL is required.")
        if self.auth_type == "api_key" and not re.fullmatch(
            r"authorization|api-key|x-[a-z0-9]+(?:-[a-z0-9]+)*",
            self.api_key_header.lower(),
        ):
            raise ValueError("Use Authorization, API-Key or an X-… API key header.")
        if self.api_key_header.lower() in {
            "x-forwarded-host", "x-forwarded-proto", "x-forwarded-for",
            "x-forwarded-port", "x-real-ip", "x-original-url", "x-rewrite-url",
        }:
            raise ValueError("That header is reserved for request routing.")
        if self.auth_type == "oauth":
            if self.oauth_client == "manual" and (not self.client_id or not self.issuer_url):
                raise ValueError("A registered OAuth client needs a client ID and issuer URL.")
            if self.metadata_url and not self.issuer_url:
                raise ValueError("A metadata URL override needs an issuer URL.")
        return self


def custom_connection(config: dict, secret: str | None, *, auth=None) -> dict:
    settings = CustomMCPConfig.model_validate({k: v for k, v in config.items() if k != "chat_user_ids"})
    headers = {}
    if settings.auth_type == "api_key":
        if not secret:
            raise ValueError("An API key is required.")
        header = settings.api_key_header
        headers[header] = f"Bearer {secret}" if header.lower() == "authorization" else secret
    if settings.auth_type == "oauth" and auth is None:
        raise ValueError("Sign in to this connector to use its tools.")
    return {
        "transport": "streamable_http", "url": settings.url, "headers": headers,
        "auth": auth, "httpx_client_factory": public_client,
        "timeout": 12, "sse_read_timeout": 30,
    }
