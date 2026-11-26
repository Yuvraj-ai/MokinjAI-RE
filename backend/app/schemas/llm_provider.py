from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.llm_profile import ProviderName

ConnectionField = Literal["api_key", "base_url", "connection"]
SourceName = Literal["openrouter", "google", "anthropic", "openai", "langchain"]
SourceGroup = Literal["limits", "prices"]


class ModelInput(BaseModel):
    id: str | None = None
    model_id: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    context_window: int | None = Field(default=None, gt=0)
    compaction_at_tokens: int | None = Field(default=None, gt=0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    input_price_per_million: float = Field(ge=0)
    output_price_per_million: float = Field(ge=0)
    cache_price_per_million: float = Field(ge=0)
    sources: dict[SourceGroup, SourceName] = Field(default_factory=dict)
    default_window: bool = False


class ProviderTestRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    provider: ProviderName
    api_key: str = ""
    base_url: str | None = None
    models: list[ModelInput] = Field(default_factory=list, max_length=500)
    save_anyway: bool = False


class ProviderModelResponse(BaseModel):
    id: str
    model_id: str
    name: str
    provider: str
    context_window: int
    compaction_at_tokens: int
    max_output_tokens: int | None
    input_price_per_million: float
    output_price_per_million: float
    cache_price_per_million: float
    status: str
    last_error: str | None
    usable: bool
    sources: dict[SourceGroup, SourceName] = Field(default_factory=dict)
    default_window: bool = False


class ProviderResponse(BaseModel):
    id: str
    workspace_id: str
    name: str
    provider: str
    base_url: str | None
    has_api_key: bool
    status: str
    last_error: str | None
    created_at: datetime
    updated_at: datetime
    models: list[ProviderModelResponse]


class ProviderListResponse(BaseModel):
    providers: list[ProviderResponse]
    total: int


class ConnectionResult(BaseModel):
    ok: bool
    field: ConnectionField | None = None
    error: str | None = None


class ModelResult(BaseModel):
    index: int
    id: str | None
    model_id: str
    ok: bool
    error: str | None = None


class ProviderTestResponse(BaseModel):
    saved: bool
    connection: ConnectionResult
    models: list[ModelResult]
    provider: ProviderResponse | None = None
    defaulted: list[str] = Field(default_factory=list)


class ProviderSyncResponse(ProviderResponse):
    added: int
    retired: int
