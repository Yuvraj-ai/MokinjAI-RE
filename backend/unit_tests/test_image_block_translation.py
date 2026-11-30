"""The standard image block as each provider integration puts it on the wire (spec R12).

Offline: only the request payload is built, nothing is sent.
"""
import base64
from types import SimpleNamespace

import pytest
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI

from app.services.agent_runtime import build_chat_model
from app.services.file_sniff import CHAT_UPLOAD_MIME_TYPES
from app.services.media_history import image_block
from app.services.model_inputs import tool_images_enabled
from unit_tests.factories import build_model
from unit_tests.image_samples import png_with_alpha, real_jpeg

JPEG = real_jpeg(8, 8)
PNG = png_with_alpha(8, 8)
JPEG_B64 = base64.b64encode(JPEG).decode()
PNG_B64 = base64.b64encode(PNG).decode()


def _human(data=JPEG):
    return [HumanMessage(content=[{"type": "text", "text": "hi"}, image_block(data)])]


def _tool_conversation(data=JPEG):
    return [
        HumanMessage(content="read it"),
        AIMessage(content="", tool_calls=[{"name": "read_file", "args": {}, "id": "t1"}]),
        ToolMessage(content=[{"type": "text", "text": "page 1"}, image_block(data)], tool_call_id="t1"),
    ]


def _walk(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk(item)


def test_openai_payload():
    payload = ChatOpenAI(model="gpt-4o", api_key="x")._get_request_payload(_human())
    assert payload["messages"][0]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": f"data:image/jpeg;base64,{JPEG_B64}"},
    }


def test_anthropic_payload():
    payload = ChatAnthropic(model="claude-sonnet-4-5", api_key="x")._get_request_payload(_human())
    assert payload["messages"][0]["content"][1] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": JPEG_B64},
    }


def test_gemini_payload():
    from langchain_google_genai.chat_models import _parse_chat_history

    _, contents = _parse_chat_history(_human())
    parts = contents[0].parts
    inline = [p.inline_data for p in parts if getattr(p, "inline_data", None) is not None]
    assert len(inline) == 1
    assert inline[0].mime_type == "image/jpeg"
    assert bytes(inline[0].data) == JPEG


def test_custom_endpoint_uses_the_openai_shape(monkeypatch):
    profile = build_model("ws", provider="custom", model_id="local", base_url="http://localhost:9/v1")
    model = build_chat_model(profile, {}, streaming=False)
    payload = model._get_request_payload(_human())
    assert payload["messages"][0]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": f"data:image/jpeg;base64,{JPEG_B64}"},
    }


def test_png_copy_keeps_its_mime():
    openai = ChatOpenAI(model="gpt-4o", api_key="x")._get_request_payload(_human(PNG))
    assert openai["messages"][0]["content"][1]["image_url"]["url"] == f"data:image/png;base64,{PNG_B64}"
    anthropic = ChatAnthropic(model="claude-sonnet-4-5", api_key="x")._get_request_payload(_human(PNG))
    assert anthropic["messages"][0]["content"][1]["source"]["media_type"] == "image/png"


def _survives(payload, b64) -> bool:
    """A base64 image part with the sample bytes inside the tool-result message."""
    messages = payload.get("messages") or payload.get("contents") or []
    for message in messages:
        text = str(message)
        if ("tool" in str(message.get("role", "")).lower() or "tool_result" in text) and b64 in text:
            return True
    return False


@pytest.mark.parametrize(
    "provider,model_id",
    [("openai", "gpt-4o"), ("anthropic", "claude-sonnet-4-5"), ("gemini", "gemini-2.5-flash")],
)
def test_tool_message_images_per_provider(provider, model_id):
    messages = _tool_conversation()
    if provider == "openai":
        payload = ChatOpenAI(model=model_id, api_key="x")._get_request_payload(messages)
        survives = _survives(payload, JPEG_B64)
    elif provider == "anthropic":
        payload = ChatAnthropic(model=model_id, api_key="x")._get_request_payload(messages)
        survives = _survives(payload, JPEG_B64)
        result = payload["messages"][-1]["content"][0]
        assert result["type"] == "tool_result"
        assert {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": JPEG_B64}} in result["content"]
        assert survives is True
    else:
        from langchain_google_genai.chat_models import _parse_chat_history

        _, contents = _parse_chat_history(messages)
        survives = any(
            getattr(part, "inline_data", None) is not None or getattr(part, "function_response", None) is not None
            for content in contents
            for part in content.parts
            if bytes(getattr(getattr(part, "inline_data", None), "data", b"") or b"") == JPEG
        )
    profile = SimpleNamespace(provider=provider, model_id=model_id, input_modalities=["text", "image"])
    # A payload that drops the image must correspond to a profile that does not enable it.
    assert survives or not tool_images_enabled(profile), (provider, survives)
    print(f"tool-message image survives for {provider}: {survives}; tool_images_enabled={tool_images_enabled(profile)}")


def test_no_audio_or_video_anywhere():
    assert not [m for m in CHAT_UPLOAD_MIME_TYPES if m.startswith(("audio/", "video/"))]
    assert image_block(JPEG)["type"] == "image"
    assert image_block(PNG)["type"] == "image"
