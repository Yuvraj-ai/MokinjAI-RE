"""Shared test factories. A model (LlmProfile) always belongs to a connection."""

from app.crypto import encrypt_api_key
from app.models.llm_profile import LlmProfile
from app.models.llm_provider import LlmProviderConnection


def build_model(
    workspace_id: str,
    *,
    provider: str = "openai",
    model_id: str = "gpt-4o-mini",
    name: str | None = None,
    api_key: str = "sk-test",
    base_url: str | None = None,
    status: str = "verified",
    connection_name: str | None = None,
    **fields,
) -> LlmProfile:
    """An unsaved model with its unsaved connection attached (adding the model adds both)."""
    connection = LlmProviderConnection(
        workspace_id=workspace_id,
        name=connection_name or f"{provider} connection",
        provider=provider,
        base_url=base_url,
        encrypted_api_key=encrypt_api_key(api_key),
        status="verified",
    )
    values = dict(
        context_window=128000,
        compaction_at_tokens=102400,
        input_price_per_million=0.15,
        output_price_per_million=0.6,
        cache_price_per_million=0.0,
    )
    values.update(fields)
    return LlmProfile(
        workspace_id=workspace_id,
        name=name or model_id,
        provider=provider,
        model_id=model_id,
        status=status,
        connection=connection,
        **values,
    )


async def make_model(db, workspace_id: str, **kwargs) -> LlmProfile:
    """Create the connection and the model, flushed (not committed)."""
    profile = build_model(workspace_id, **kwargs)
    db.add(profile)
    await db.flush()
    return profile
