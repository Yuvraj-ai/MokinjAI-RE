from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PreviewKind = Literal["image", "pdf", "text", "table"]


class ChatFileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    mime_type: str
    size: int
    category: Literal["image", "document", "other"]
    width: int | None = None
    height: int | None = None
    origin: str
    created_at: datetime
    expires_at: datetime
    status: Literal["active", "expired", "deleted"]
    previewable: PreviewKind | None = None


class SaveToLibraryRequest(BaseModel):
    folder_id: str | None = None
    # No min_length: an empty name must reach the service and answer 400 name_required.
    name: str | None = Field(default=None, max_length=255)
