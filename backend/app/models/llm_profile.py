import uuid
from datetime import datetime

from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class LlmProfile(Base):
    __tablename__ = "llm_profiles"
    __table_args__ = (
        UniqueConstraint("provider_connection_id", "model_id", name="uq_llm_profiles_connection_model"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # Unused since provider connections; kept for history.
    base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Unused since provider connections; kept for history.
    encrypted_api_key: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    provider_connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("llm_providers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    context_window: Mapped[int] = mapped_column(Integer, nullable=False)
    compaction_at_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    # Explicit per-model completion ceiling; overrides the LangChain model profile.
    max_output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_price_per_million: Mapped[float] = mapped_column(nullable=False)
    output_price_per_million: Mapped[float] = mapped_column(nullable=False)
    cache_price_per_million: Mapped[float] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # {"limits"?: source, "prices"?: source, "inputs"?: source, "default_window"?: true,
    # "inputs_unconfirmed"?: true}; a missing source key means the user owns that group.
    metadata_sources: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # What the model accepts: ["text"] or ["text", "image"]. Text is always present. The Python
    # default keeps a flushed object usable (an async session cannot lazy-load a server default).
    input_modalities: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=lambda: ["text"], server_default=text("""'["text"]'::jsonb""")
    )
    # [{"level": "off"|"minimal"|..., "api_value": str | None}] in level order; None means no
    # reasoning control (see services/reasoning_levels.py).
    reasoning_levels: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace = relationship("Workspace", back_populates="llm_profiles")
    connection = relationship("LlmProviderConnection", back_populates="models")
