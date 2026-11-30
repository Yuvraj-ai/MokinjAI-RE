"""What a model accepts as input. Text is always present; Image is optional."""

TEXT = "text"
IMAGE = "image"


def normalise_input_modalities(value: object) -> list[str]:
    """`["text"]` or `["text", "image"]`; anything that does not name image gives text only."""
    if isinstance(value, list) and IMAGE in value:
        return [TEXT, IMAGE]
    return [TEXT]


def accepts_image(value: object) -> bool:
    return IMAGE in normalise_input_modalities(value)
