import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint, func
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
    # Nullable for now: existing writers create profiles without a connection.
    # Task 4 tightens this to NOT NULL once every writer creates one.
    provider_connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("llm_providers.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    context_window: Mapped[int] = mapped_column(Integer, nullable=False)
    compaction_at_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    # Explicit per-model completion ceiling; overrides the LangChain model profile.
    max_output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_price_per_million: Mapped[float] = mapped_column(nullable=False)
    output_price_per_million: Mapped[float] = mapped_column(nullable=False)
    cache_price_per_million: Mapped[float] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace = relationship("Workspace", back_populates="llm_profiles")
    connection = relationship("LlmProviderConnection", back_populates="models")
