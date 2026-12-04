from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CatalogEntryResponse(BaseModel):
    id: str
    display_name: str
    description: str
    transport: str
    auth_type: str
    secret_label: str | None
    config_fields: list[str]
    docs_url: str | None


class CatalogResponse(BaseModel):
    entries: list[CatalogEntryResponse]
    total: int


class ConnectorCreate(BaseModel):
    # Authentication scope is derived from the connector settings on the server.
    model_config = ConfigDict(extra="forbid")

    connector_type: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    auth_secret: str = ""
    trust_server: bool = False
    config: dict[str, Any] = Field(default_factory=dict)


class ConnectorUpdate(BaseModel):
    # No `connector_type`: a credential is meaningful only for the endpoint and auth
    # header of the type it was entered for, so changing the type would reinterpret it.
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    auth_secret: str = ""
    trust_server: bool = False
    config: dict[str, Any] = Field(default_factory=dict)


class ConnectorResponse(BaseModel):
    """Every field a caller may see. There is no field for the ciphertext or the
    plaintext, so a secret cannot be serialised by building one of these."""

    id: str
    workspace_id: str
    connector_type: str
    display_name: str
    name: str
    transport: str
    auth_type: str
    auth_scope: str
    status: str
    has_auth: bool
    config: dict[str, Any]
    oauth_connected: bool = False
    tools: list[str]
    last_error: str | None
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ConnectorListResponse(BaseModel):
    connectors: list[ConnectorResponse]
    total: int


class MCPCallback(BaseModel):
    state: str = Field(min_length=1, max_length=64)
    code: str = Field("", max_length=4096)
    error: bool = False
