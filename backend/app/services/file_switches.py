"""An agent's file switches: which file features a run may use.

They are stored in `agents.files` (NULL means all off; `schemas.agent.AgentFiles` is the shape).
A malformed value never raises: it reads as all off and logs one warning.
"""

from dataclasses import dataclass

from app.logging import logger


@dataclass(frozen=True)
class FileSwitches:
    document_upload: bool
    document_output: bool
    media_upload: bool

    @classmethod
    def off(cls) -> "FileSwitches":
        return cls(document_upload=False, document_output=False, media_upload=False)


def resolve_file_switches(agent) -> FileSwitches:
    value = getattr(agent, "files", None)
    if value is None:
        return FileSwitches.off()
    if not isinstance(value, dict):
        logger.warning(
            f"Agent {getattr(agent, 'id', '?')}: file switches are not an object "
            f"({type(value).__name__}); treating them as off"
        )
        return FileSwitches.off()
    media = value.get("media_upload")
    return FileSwitches(
        document_upload=value.get("document_upload") is True,
        document_output=value.get("document_output") is True,
        media_upload=isinstance(media, list) and "image" in media,
    )
