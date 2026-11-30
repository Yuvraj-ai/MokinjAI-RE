"""What a model accepts as input. Text is always present; Image is optional."""

from collections.abc import Mapping

TEXT = "text"
IMAGE = "image"


def normalise_input_modalities(value: object) -> list[str]:
    """`["text"]` or `["text", "image"]`; anything that does not name image gives text only."""
    if isinstance(value, list) and IMAGE in value:
        return [TEXT, IMAGE]
    return [TEXT]


def accepts_image(value: object) -> bool:
    return IMAGE in normalise_input_modalities(value)


def model_accepts_tool_images(input_modalities: object, profile: Mapping | None) -> bool:
    """True when the model takes Image input and can receive an image inside a tool result."""
    return accepts_image(input_modalities) and bool((profile or {}).get("image_tool_message"))


def tool_images_enabled(llm_profile) -> bool:
    """`model_accepts_tool_images` for a stored model.

    The LangChain profile is empty for Custom endpoints and unknown ids, so those get text only.
    """
    from app.services.model_profiles import lookup_profile

    profile = lookup_profile(llm_profile.provider, getattr(llm_profile, "model_id", ""))
    return model_accepts_tool_images(getattr(llm_profile, "input_modalities", None), profile)
