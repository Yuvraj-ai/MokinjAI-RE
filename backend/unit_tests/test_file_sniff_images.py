"""is_unsupported_image: name HEIC, AVIF, BMP and TIFF so the upload route can answer for them."""
import pytest

from app.services.file_sniff import CHAT_UPLOAD_MIME_TYPES, FileTypeError, is_unsupported_image, sniff_family
from unit_tests.file_samples import exe_bytes, pdf_bytes
from unit_tests.image_samples import (
    animated_webp,
    bmp_bytes,
    gif_frames,
    heic_bytes,
    real_jpeg,
    real_png,
    tiff_bytes,
)


@pytest.mark.parametrize(
    "data",
    [
        heic_bytes(),
        b"\x00\x00\x00\x1cftypavif" + b"\x00" * 32,
        b"\x00\x00\x00\x1cftypmif1" + b"\x00" * 32,
        bmp_bytes(),
        tiff_bytes(),
        b"MM\x00*" + b"\x00" * 32,
    ],
)
def test_heic_bmp_tiff_are_unsupported_images(data):
    assert is_unsupported_image(data) is True


@pytest.mark.parametrize(
    "data",
    [
        real_png(),
        real_jpeg(),
        gif_frames(2),
        animated_webp(2),
        pdf_bytes(),
        exe_bytes(),
        b"hello",
        b"BM",
        b"",
    ],
)
def test_allowed_and_other_content_is_not(data):
    assert is_unsupported_image(data) is False


def test_sniff_family_still_rejects_heic_with_type_mismatch():
    with pytest.raises(FileTypeError):
        sniff_family(heic_bytes(), CHAT_UPLOAD_MIME_TYPES)
