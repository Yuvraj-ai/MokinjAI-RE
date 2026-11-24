"""Pure grouping logic for the provider-connection backfill (no DB access)."""

from dataclasses import dataclass, field
from urllib.parse import urlparse

# (profile_id, workspace_id, provider, base_url, api_key_plaintext)
ProfileKey = tuple[str, str, str, str | None, str]

_LABELS = {"openai": "OpenAI", "anthropic": "Anthropic", "gemini": "Gemini"}


@dataclass
class ConnectionGroup:
    workspace_id: str
    provider: str
    base_url: str | None
    api_key_plaintext: str
    profile_ids: list[str] = field(default_factory=list)
    name: str = ""


def connection_name(provider: str, base_url: str | None) -> str:
    if provider in _LABELS:
        return _LABELS[provider]
    host = urlparse(base_url).hostname if base_url else None
    label = provider.capitalize()
    return f"{label} · {host}" if host else label


def group_profiles(rows: list[ProfileKey]) -> list[ConnectionGroup]:
    """One group per distinct (workspace, provider, base_url, key), in first-seen order."""
    groups: dict[tuple, ConnectionGroup] = {}
    for profile_id, workspace_id, provider, base_url, key in rows:
        ident = (workspace_id, provider, base_url, key)
        group = groups.get(ident)
        if group is None:
            group = groups[ident] = ConnectionGroup(
                workspace_id, provider, base_url, key, [], connection_name(provider, base_url)
            )
        group.profile_ids.append(profile_id)
    return list(groups.values())


def split_duplicate_models(
    groups: list[ConnectionGroup], model_ids: dict[str, str]
) -> list[ConnectionGroup]:
    """Keep (connection, model_id) unique: a later duplicate model_id in a group
    moves to an extra connection named "<name> (2)", "(3)", ... Order is stable."""
    out: list[ConnectionGroup] = []
    for group in groups:
        buckets: list[ConnectionGroup] = []
        seen: list[set[str]] = []
        for pid in group.profile_ids:
            model = model_ids[pid]
            for i, models in enumerate(seen):
                if model not in models:
                    models.add(model)
                    buckets[i].profile_ids.append(pid)
                    break
            else:
                n = len(buckets) + 1
                name = group.name if n == 1 else f"{group.name} ({n})"
                buckets.append(
                    ConnectionGroup(
                        group.workspace_id, group.provider, group.base_url,
                        group.api_key_plaintext, [pid], name,
                    )
                )
                seen.append({model})
        out.extend(buckets)
    return out
