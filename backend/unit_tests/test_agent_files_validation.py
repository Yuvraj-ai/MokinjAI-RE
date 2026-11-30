import pytest

from app.services.agent_validation import AgentValidationError, FieldError, normalise_files


def _errors(raw) -> list[FieldError]:
    with pytest.raises(AgentValidationError) as exc:
        normalise_files(raw)
    return exc.value.errors


def test_none_and_all_off_normalise_to_none():
    assert normalise_files(None) is None
    assert normalise_files({}) is None
    off = {"media_upload": [], "document_upload": False, "document_output": False}
    assert normalise_files(off) is None


def test_missing_keys_default_off():
    assert normalise_files({"document_upload": True}) == {
        "media_upload": [],
        "document_upload": True,
        "document_output": False,
    }


def test_media_upload_accepts_only_image_and_dedupes():
    assert normalise_files({"media_upload": ["image", "image"]}) == {
        "media_upload": ["image"],
        "document_upload": False,
        "document_output": False,
    }
    assert _errors({"media_upload": ["image", "audio"]}) == [
        FieldError("files.media_upload", "accepts only image")
    ]


@pytest.mark.parametrize("kind", ["audio", "video"])
def test_audio_and_video_are_rejected(kind):
    assert _errors({"media_upload": [kind]}) == [
        FieldError("files.media_upload", "accepts only image")
    ]


def test_unknown_key_is_a_field_error():
    assert _errors({"foo": True}) == [FieldError("files.foo", "is not a known setting")]


@pytest.mark.parametrize("value", ["yes", ["image"], 3, [], "", 0, False])
def test_non_object_is_an_error(value):
    assert _errors(value) == [FieldError("files", "must be an object")]


@pytest.mark.parametrize("key", ["document_upload", "document_output"])
@pytest.mark.parametrize("value", [None, "yes", 1, 0])
def test_flags_must_be_booleans(key, value):
    assert _errors({key: value}) == [FieldError(f"files.{key}", "must be true or false")]


@pytest.mark.parametrize("value", ["image", None, {"image": True}])
def test_media_upload_must_be_a_list(value):
    assert _errors({"media_upload": value}) == [FieldError("files.media_upload", "must be a list")]


def test_media_upload_with_a_non_string_entry_is_refused():
    assert _errors({"media_upload": [1]}) == [FieldError("files.media_upload", "accepts only image")]


def test_model_without_image_input_does_not_block_the_save():
    assert normalise_files({"media_upload": ["image"]})["media_upload"] == ["image"]


def test_errors_accumulate():
    errors = _errors({"foo": 1, "document_upload": "x"})
    assert {e.field for e in errors} == {"files.foo", "files.document_upload"}
