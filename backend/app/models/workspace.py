import uuid
from datetime import datetime
from sqlalchemy import String, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    owner = relationship("User", back_populates="owned_workspaces")
    members = relationship("WorkspaceMember", back_populates="workspace", cascade="all, delete-orphan")
    workflows = relationship("Workflow", back_populates="workspace", cascade="all, delete-orphan")
    file_folders = relationship("FileFolder", back_populates="workspace", cascade="all, delete-orphan")
    api_keys = relationship("ApiKey", back_populates="workspace", cascade="all, delete-orphan")
    audit_logs = relationship("AuditLog", back_populates="workspace", cascade="all, delete-orphan")
    prompt_templates = relationship("PromptTemplate", back_populates="workspace", cascade="all, delete-orphan")
    llm_profiles = relationship("LlmProfile", back_populates="workspace", cascade="all, delete-orphan")
    llm_providers = relationship("LlmProviderConnection", back_populates="workspace", cascade="all, delete-orphan")
    structured_outputs = relationship(
        "StructuredOutput", back_populates="workspace", cascade="all, delete-orphan"
    )
    tools = relationship("Tool", back_populates="workspace", cascade="all, delete-orphan")
    skills = relationship("Skill", back_populates="workspace", cascade="all, delete-orphan")
    external_database_connections = relationship(
        "ExternalDatabaseConnection", back_populates="workspace", cascade="all, delete-orphan"
    )
    connector_instances = relationship(
        "ConnectorInstance", back_populates="workspace", cascade="all, delete-orphan"
    )
    agents = relationship("Agent", back_populates="workspace", cascade="all, delete-orphan")
    search_credentials = relationship(
        "SearchCredential", back_populates="workspace", cascade="all, delete-orphan"
    )


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"

    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(50), nullable=False)  # owner, admin, editor, viewer

    workspace = relationship("Workspace", back_populates="members")
    user = relationship("User", back_populates="workspace_memberships")
