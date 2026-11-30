"""Image readers and the shared image-encoding helpers (Pillow is imported lazily)."""

from __future__ import annotations

import base64
import io
import os

from .. import render
from ..limits import IMAGES_TOTAL_MAX_BYTES, JPEG_QUALITY, PAGE_IMAGE_MAX_SIDE, PIXEL_CAP
from ..paths import Resolved

NO_IMAGES_SENTENCE = (
    "page images need a model with Image input and image-in-tool-result support; this model cannot "
    'receive images inside a tool result. Extract the text instead (read_file without as="images").'
)


def has_alpha(image) -> bool:
    return image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)


def encode_jpeg(image) -> bytes:
    """JPEG at the fixed quality; transparency is flattened onto white."""
    if has_alpha(image):
        from PIL import Image

        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.split()[3])
        image = flat
    elif image.mode != "RGB":
        image = image.convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return buffer.getvalue()


def encode_png(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def fit_budget(items: list[str], *, limit: int = IMAGES_TOTAL_MAX_BYTES) -> tuple[list[str], int]:
    """Keep leading base64 strings while their summed length stays within `limit`.

    Returns the kept strings and how many were left out.
    """
    kept: list[str] = []
    used = 0
    for item in items:
        if used + len(item) > limit:
            break
        kept.append(item)
        used += len(item)
    return kept, len(items) - len(kept)


def block(mime_type: str, data: bytes) -> dict:
    return {"mime_type": mime_type, "base64": base64.b64encode(data).decode("ascii")}


def dimensions(real: str) -> tuple[int, int, str]:
    from PIL import Image

    with Image.open(real) as image:
        return image.size[0], image.size[1], image.mode


def read(state, resolved: Resolved, args: dict) -> dict:
    from PIL import Image

    path = args["path"]
    size = os.path.getsize(resolved.real)
    with Image.open(resolved.real) as image:
        width, height = image.size
        facts = [f"path: {resolved.virtual}", f"dimensions: {width}x{height}", f"mode: {image.mode}", f"size: {size}"]
        if width * height > PIXEL_CAP:
            return render.result(
                False, f"'{path}' is {width}x{height} pixels, over the {PIXEL_CAP:,} pixel limit; it was not decoded"
            )
        if args.get("images") is False:
            out = render.result(True, "\n".join([*facts, NO_IMAGES_SENTENCE]))
            out["_record"] = (True, None)
            return out
        image.load()
        if max(width, height) > PAGE_IMAGE_MAX_SIDE:
            image.thumbnail((PAGE_IMAGE_MAX_SIDE, PAGE_IMAGE_MAX_SIDE))
        if has_alpha(image):
            item = block("image/png", encode_png(image))
        else:
            item = block("image/jpeg", encode_jpeg(image))
    kept, left_out = fit_budget([item["base64"]])
    if left_out:
        out = render.result(True, "\n".join([*facts, "the image is too large to return in one result"]))
        out["_record"] = (False, None)
        return out
    out = render.result(True, "\n".join([*facts, "image attached"]), images=[item])
    out["_record"] = (True, None)
    return out
