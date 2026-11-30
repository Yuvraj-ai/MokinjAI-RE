"""The pure helper that normalises a model's input modalities."""

import pytest

from app.services.model_inputs import accepts_image, normalise_input_modalities


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, ["text"]),
        ([], ["text"]),
        (["text"], ["text"]),
        (["image"], ["text", "image"]),
        (["image", "image", "text"], ["text", "image"]),
        (["audio"], ["text"]),
        ("image", ["text"]),
        (["text", "image"], ["text", "image"]),
    ],
)
def test_normalise_input_modalities(value, expected):
    assert normalise_input_modalities(value) == expected


def test_accepts_image():
    assert accepts_image(["text", "image"]) is True
    assert accepts_image(None) is False
