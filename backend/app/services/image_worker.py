"""Image worker: decode an untrusted image and return a stripped model copy.

Runs as ``python -s -m app.services.image_worker <max_pixels> <max_side>`` through
``limited_worker.run_worker`` (CPU, memory, wall-clock and output limits). Imports
the standard library, Pillow and the launcher only, so the process never loads
application settings or secrets.

Answer frame: 4-byte big-endian length of a UTF-8 JSON header, the header, then the
model-copy bytes (empty when the file is rejected).
"""

import errno
import io
import json
import struct
import warnings
from collections.abc import Sequence

from PIL import Image, ImageOps

from app.services.limited_worker import worker_entry

# The owner's decoder list. MPO files (multi-picture JPEG from phones) open as JPEG.
ALLOWED_FORMATS = ["PNG", "JPEG", "WEBP", "GIF"]
_ALPHA_MODES = {"RGBA", "LA", "PA"}


def _has_alpha(image: Image.Image) -> bool:
    if image.mode in _ALPHA_MODES:
        return True
    return image.mode in {"P", "L", "RGB"} and "transparency" in image.info


def _to_eight_bit(image: Image.Image) -> Image.Image:
    """Scale 16-bit and 32-bit grayscale into 8 bits instead of saturating."""
    if image.mode in {"I;16", "I;16L", "I;16B", "I;16N"}:
        image = image.convert("I")
    if image.mode == "I":
        image = image.point(lambda value: value * (1 / 256)).convert("L")
    elif image.mode == "F":
        image = image.point(lambda value: value * 255).convert("L")
    return image


def _reject(reason: str) -> tuple[dict, bytes]:
    return {"ok": False, "reason": reason}, b""


def _decode(data: bytes, max_pixels: int, max_side: int) -> tuple[dict, bytes]:
    try:
        image = Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS)
    except Image.DecompressionBombError:
        return _reject("pixel_cap")
    except Image.DecompressionBombWarning:
        return _reject("pixel_cap")
    except (Image.UnidentifiedImageError, ValueError, SyntaxError):
        return _reject("format")
    except OSError as exc:
        if exc.errno == errno.ENOMEM:
            raise MemoryError from exc
        return _reject("format")
    try:
        image.seek(0)
        width, height = image.size
        if width * height > max_pixels:
            return _reject("pixel_cap")
        image.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return _reject("pixel_cap")
    except OSError as exc:
        if exc.errno == errno.ENOMEM:
            raise MemoryError from exc
        return _reject("corrupt")
    except (SyntaxError, ValueError, EOFError):
        return _reject("corrupt")

    image = ImageOps.exif_transpose(image)
    width, height = image.size
    image = _to_eight_bit(image)
    if _has_alpha(image):
        image = image.convert("RGBA")
        out_format, mime = "PNG", "image/png"
        options: dict = {}
    else:
        image = image.convert("RGB")
        out_format, mime = "JPEG", "image/jpeg"
        options = {"quality": 85}
    image.thumbnail((max_side, max_side))
    buffer = io.BytesIO()
    # No exif, icc_profile or info arguments: the model copy carries no metadata.
    image.save(buffer, out_format, **options)
    return (
        {
            "ok": True,
            "width": width,
            "height": height,
            "model_width": image.size[0],
            "model_height": image.size[1],
            "mime_type": mime,
        },
        buffer.getvalue(),
    )


def transform(data: bytes, max_pixels: int, max_side: int) -> tuple[dict, bytes]:
    """Return ``(header, model_bytes)``; a rejected file gives ``ok: False`` and a reason."""
    previous = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            return _decode(data, max_pixels, max_side)
    finally:
        Image.MAX_IMAGE_PIXELS = previous


def main(data: bytes, argv: Sequence[str]) -> bytes:
    max_pixels, max_side = int(argv[0]), int(argv[1])
    header, model = transform(data, max_pixels, max_side)
    raw = json.dumps(header).encode("utf-8")
    return struct.pack(">I", len(raw)) + raw + model


if __name__ == "__main__":
    worker_entry(main)
