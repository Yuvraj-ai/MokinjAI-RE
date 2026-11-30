"""The image worker: decode, orient, strip, resize, never trust the input."""
import errno
import io
import json
import struct
import time
import warnings

import pytest
from PIL import Image

from app.services import image_worker
from app.services.image_worker import main, transform
from app.services.limited_worker import WorkerLimits, run_worker
from unit_tests.image_samples import (
    animated_webp,
    bmp_bytes,
    bomb_png,
    cmyk_jpeg,
    gif_frames,
    gray16_png,
    jpeg_with_exif,
    la_png,
    mpo_jpeg,
    palette_png_with_transparency,
    png_with_alpha,
    real_jpeg,
    real_png,
    real_webp,
    tiff_bytes,
    truncated_jpeg,
)

MAXP = 40_000_000
SIDE = 2000


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize(
    "sample", [real_png, real_jpeg, real_webp, lambda: gif_frames(3)], ids=["png", "jpeg", "webp", "gif"]
)
def test_png_jpeg_webp_gif_each_produce_a_model_copy(sample):
    header, copy = transform(sample(), MAXP, SIDE)
    assert header["ok"] is True
    assert max(_open(copy).size) <= SIDE


def test_exif_orientation_and_gps():
    header, copy = transform(jpeg_with_exif(size=(80, 40), orientation=6), MAXP, SIDE)
    assert (header["width"], header["height"]) == (40, 80)
    assert (header["model_width"], header["model_height"]) == (40, 80)
    image = _open(copy)
    assert image.size == (40, 80)
    assert not image.getexif()
    assert b"Exif" not in copy
    assert "icc_profile" not in image.info


def test_never_enlarges_and_downsizes_to_max_side():
    _, small = transform(real_png(64, 48), MAXP, SIDE)
    assert _open(small).size == (64, 48)
    _, big = transform(real_png(4000, 3000), MAXP, SIDE)
    assert _open(big).size == (2000, 1500)


def test_opaque_images_become_jpeg_and_alpha_becomes_png():
    header, copy = transform(real_png(), MAXP, SIDE)
    assert header["mime_type"] == "image/jpeg"
    assert _open(copy).format == "JPEG"
    header, copy = transform(png_with_alpha(), MAXP, SIDE)
    assert header["mime_type"] == "image/png"
    assert _open(copy).mode == "RGBA"


def test_palette_transparency_keeps_alpha():
    header, copy = transform(palette_png_with_transparency(), MAXP, SIDE)
    assert header["ok"] is True
    assert header["mime_type"] == "image/png"
    assert _open(copy).mode == "RGBA"


def test_la_mode_keeps_alpha():
    header, _ = transform(la_png(), MAXP, SIDE)
    assert header["ok"] is True
    assert header["mime_type"] == "image/png"


def test_cmyk_jpeg_converts():
    header, copy = transform(cmyk_jpeg(), MAXP, SIDE)
    assert header["ok"] is True
    assert _open(copy).mode == "RGB"


def test_sixteen_bit_gray_is_scaled_not_saturated():
    header, copy = transform(gray16_png(40000), MAXP, SIDE)
    assert header["ok"] is True
    pixel = _open(copy).convert("L").getpixel((0, 0))
    assert 150 <= pixel <= 160, pixel


def test_mpo_is_accepted():
    header, _ = transform(mpo_jpeg(), MAXP, SIDE)
    assert header["ok"] is True


def test_the_decoder_list_is_the_owners_four_formats(monkeypatch):
    seen = {}
    real_open = Image.open

    def spy(fp, mode="r", formats=None):
        seen["formats"] = formats
        return real_open(fp, mode, formats)

    monkeypatch.setattr(image_worker.Image, "open", spy)
    transform(real_png(), MAXP, SIDE)
    assert seen["formats"] == ["PNG", "JPEG", "WEBP", "GIF"]


def test_gif_first_frame_only():
    _, copy = transform(gif_frames(30), MAXP, SIDE)
    red, _, blue = _open(copy).convert("RGB").getpixel((0, 0))
    assert red > 200 and blue < 60


def test_animated_webp_first_frame():
    header, copy = transform(animated_webp(5), MAXP, SIDE)
    assert header["ok"] is True
    assert getattr(_open(copy), "n_frames", 1) == 1


def test_pixel_cap_boundaries():
    assert transform(real_png(100, 100), 10_000, SIDE)[0]["ok"] is True
    assert transform(real_png(101, 100), 10_000, SIDE)[0] == {"ok": False, "reason": "pixel_cap"}
    assert transform(real_png(150, 100), 10_000, SIDE)[0]["reason"] == "pixel_cap"
    assert transform(real_png(300, 100), 10_000, SIDE)[0]["reason"] == "pixel_cap"


def test_bomb_png_is_rejected_before_decoding():
    started = time.monotonic()
    header, copy = transform(bomb_png(7000, 7000), 10_000_000, SIDE)
    assert header == {"ok": False, "reason": "pixel_cap"}
    assert copy == b""
    assert time.monotonic() - started < 5


def test_unsupported_formats_are_format():
    for data in (bmp_bytes(), tiff_bytes(), b"not an image"):
        assert transform(data, MAXP, SIDE)[0] == {"ok": False, "reason": "format"}


def test_truncated_jpeg_is_corrupt():
    assert transform(truncated_jpeg(), MAXP, SIDE)[0] == {"ok": False, "reason": "corrupt"}


def test_enomem_oserror_is_a_memory_error_not_corrupt(monkeypatch):
    sample = real_png()

    def boom(self, *args, **kwargs):
        raise OSError(errno.ENOMEM, "x")

    monkeypatch.setattr(Image.Image, "load", boom)
    with pytest.raises(MemoryError):
        transform(sample, MAXP, SIDE)


def test_transform_does_not_leak_global_pillow_state():
    before = Image.MAX_IMAGE_PIXELS
    filters = list(warnings.filters)
    transform(real_png(), 1234, SIDE)
    assert Image.MAX_IMAGE_PIXELS == before
    assert warnings.filters == filters


def test_main_frames_header_and_bytes():
    out = main(real_png(), [str(MAXP), str(SIDE)])
    (length,) = struct.unpack(">I", out[:4])
    header = json.loads(out[4 : 4 + length])
    assert header["ok"] is True
    _, copy = transform(real_png(), MAXP, SIDE)
    assert out[4 + length :] == copy


async def test_worker_subprocess_round_trip():
    out = await run_worker(
        "app.services.image_worker",
        real_png(),
        WorkerLimits(10, 512, 20.0, 24 * 1024 * 1024),
        [str(MAXP), str(SIDE)],
    )
    (length,) = struct.unpack(">I", out[:4])
    assert json.loads(out[4 : 4 + length])["ok"] is True
