"""Real image bytes for the chat image upload tests (a helper, no tests)."""

import io
import struct
import zlib

from PIL import Image


def _save(image: Image.Image, fmt: str, **kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


def real_png(width: int = 64, height: int = 48, mode: str = "RGB", color=(200, 30, 30)) -> bytes:
    return _save(Image.new(mode, (width, height), color), "PNG")


def real_jpeg(width: int = 64, height: int = 48, color=(30, 120, 200)) -> bytes:
    return _save(Image.new("RGB", (width, height), color), "JPEG")


def real_webp(width: int = 64, height: int = 48, color=(30, 200, 120)) -> bytes:
    return _save(Image.new("RGB", (width, height), color), "WEBP")


def png_with_alpha(width: int = 32, height: int = 32) -> bytes:
    return _save(Image.new("RGBA", (width, height), (10, 200, 10, 128)), "PNG")


def palette_png_with_transparency() -> bytes:
    image = Image.new("P", (16, 16), 0)
    image.putpalette([255, 0, 0, 0, 255, 0] + [0, 0, 0] * 254)
    image.info["transparency"] = 0
    return _save(image, "PNG", transparency=0)


def la_png() -> bytes:
    return _save(Image.new("LA", (16, 16), (100, 128)), "PNG")


def gray16_png(value: int = 40000, size: int = 8) -> bytes:
    """A 16-bit grayscale PNG built by hand (Pillow cannot write one directly)."""
    rows = b"".join(b"\x00" + struct.pack(">H", value) * size for _ in range(size))
    return _png_from_chunks(size, size, 16, 0, rows)


def cmyk_jpeg() -> bytes:
    return _save(Image.new("CMYK", (32, 32), (0, 100, 100, 0)), "JPEG")


def jpeg_with_exif(size=(80, 40), orientation: int = 6, gps: bool = True) -> bytes:
    exif = Image.Exif()
    exif[0x0112] = orientation
    if gps:
        gps_ifd = exif.get_ifd(0x8825)
        gps_ifd[1] = "N"
        gps_ifd[2] = (51.0, 30.0, 0.0)
        gps_ifd[3] = "W"
        gps_ifd[4] = (0.0, 7.0, 0.0)
    data = _save(Image.new("RGB", size, (20, 90, 160)), "JPEG", exif=exif)
    if gps:
        check = Image.open(io.BytesIO(data)).getexif().get_ifd(0x8825)
        assert check, "the sample must carry GPS"
    return data


def gif_frames(n: int, size=(16, 16)) -> bytes:
    frames = [Image.new("RGB", size, (255, 0, 0))]
    frames += [Image.new("RGB", size, (0, 0, 255)) for _ in range(n - 1)]
    return _save(frames[0], "GIF", save_all=True, append_images=frames[1:], loop=0)


def animated_webp(n: int) -> bytes:
    frames = [Image.new("RGB", (16, 16), (255 if i == 0 else 0, 0, 0 if i == 0 else 255)) for i in range(n)]
    return _save(frames[0], "WEBP", save_all=True, append_images=frames[1:], lossless=True)


def mpo_jpeg() -> bytes:
    first = Image.new("RGB", (32, 32), (200, 10, 10))
    second = Image.new("RGB", (32, 32), (10, 10, 200))
    return _save(first, "MPO", save_all=True, append_images=[second])


def bmp_bytes() -> bytes:
    return _save(Image.new("RGB", (8, 8), (1, 2, 3)), "BMP")


def tiff_bytes() -> bytes:
    return _save(Image.new("RGB", (8, 8), (1, 2, 3)), "TIFF")


def heic_bytes() -> bytes:
    return b"\x00\x00\x00\x18ftypheic" + b"\x00" * 32


def truncated_jpeg() -> bytes:
    noise = Image.effect_noise((200, 200), 80).convert("RGB")
    data = _save(noise, "JPEG")
    return data[: len(data) // 2]


def _png_from_chunks(width: int, height: int, depth: int, color_type: int, raw_rows: bytes) -> bytes:
    def chunk(tag: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(tag + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, depth, color_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw_rows))
        + chunk(b"IEND", b"")
    )


def _streamed_png(width: int, height: int, color_type: int, bytes_per_pixel: int) -> bytes:
    """A big uniform 8-bit PNG built one zero row at a time, so the pixels are never held."""

    def chunk(tag: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(tag + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)

    row = b"\x00" * (1 + width * bytes_per_pixel)
    compressor = zlib.compressobj(9)
    parts = []
    for _ in range(height):
        parts.append(compressor.compress(row))
    parts.append(compressor.flush())
    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", b"".join(parts))
        + chunk(b"IEND", b"")
    )


def bomb_png(width: int, height: int) -> bytes:
    """Grayscale 8-bit: tiny on disk, huge when decoded."""
    return _streamed_png(width, height, 0, 1)


def big_rgb_png(width: int, height: int) -> bytes:
    return _streamed_png(width, height, 2, 3)
