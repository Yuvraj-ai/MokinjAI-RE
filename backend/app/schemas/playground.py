"""Playground session schemas (plan Task 2)."""

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.schemas.chat_file import ChatFileResponse
from app.services.output_formats import ALL_OUTPUT_FORMATS, DEFAULT_OUTPUT_FORMAT


class ChatSessionCreate(BaseModel):
    agent_id: str


class ChatSessionUpdate(BaseModel):
    title: str | None = None


class ChatSessionResponse(BaseModel):
    id: str
    workspace_id: str
    agent_id: str
    title: str
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class ChatSessionListResponse(BaseModel):
    sessions: list[ChatSessionResponse]
    total: int


class ChatMessageResponse(BaseModel):
    id: str
    session_id: str
    role: str
    content: str
    reasoning: str | None
    activity: list[dict[str, Any]] | None
    structured: dict[str, Any] | None
    status: str | None
    usage: dict[str, Any] | None
    cost_usd: float | None
    execution_id: str | None
    # How the reply was generated (and so how to render it). Rows from before
    # the feature have none and read as Markdown.
    output_format: str = DEFAULT_OUTPUT_FORMAT
    openui_repair: dict[str, Any] | None = None
    # Chat files linked to this message (uploads on a user turn, generated files on a
    # reply), with their status so an expired file can read "no longer available".
    attachments: list[ChatFileResponse] = []
    created_at: datetime


class ChatSessionDetailResponse(ChatSessionResponse):
    messages: list[ChatMessageResponse]


class PlaygroundChatRequest(BaseModel):
    # The same 32 000-char bound the old agents chat path enforced. It may be empty (or
    # whitespace) only when attachments are sent: see `message_not_empty`.
    content: str = Field(max_length=32_000)
    # What the model is asked to generate for this turn. Validated against the
    # agent's current model in the router; omitted means Markdown.
    output_format: str = DEFAULT_OUTPUT_FORMAT
    # Unsent uploads of this session. Only absurd input is a 422 here; the real limits
    # are service checks that answer 400 (`check_attachment_ids`, `prepare_attachments`).
    attachment_ids: list[Annotated[str, StringConstraints(max_length=64)]] = Field(
        default_factory=list, max_length=100
    )

    @field_validator("output_format")
    @classmethod
    def known_output_format(cls, value: str) -> str:
        if value not in ALL_OUTPUT_FORMATS:
            raise ValueError(f"output_format must be one of {', '.join(ALL_OUTPUT_FORMATS)}")
        return value

    @model_validator(mode="after")
    def message_not_empty(self) -> "PlaygroundChatRequest":
        if not self.content.strip() and not self.attachment_ids:
            raise ValueError("the message cannot be empty")
        return self


class OpenUIRepairRequest(BaseModel):
    # Problems the browser found. Untrusted: the service caps count and length.
    issues: list[str] = Field(default_factory=list)
