"""Cover and picture handling."""
from __future__ import annotations

import io

from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 120_000_000
# Only ordinary picture types: Pillow also has readers that start other programs.
KINDS = ("JPEG", "PNG", "GIF", "WEBP", "BMP")


def sniff_image(data: bytes) -> tuple[str, str] | None:
    """(extension, media type) of a raster image, judged by its content."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if data[:2] == b"BM":
        return "bmp", "image/bmp"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def image_width(data: bytes) -> int:
    try:
        with Image.open(io.BytesIO(data), formats=KINDS) as im:
            return im.width
    except Exception:  # noqa: BLE001 - Pillow raises many kinds for a damaged picture
        return 0


def to_jpeg(data: bytes, max_size: tuple[int, int] | None = None, quality: int = 88) -> bytes | None:
    """Re-encode any image as an RGB JPEG no larger than max_size. None if unreadable."""
    try:
        with Image.open(io.BytesIO(data), formats=KINDS) as im:
            if im.format == "JPEG" and max_size:
                im.draft(None, max_size)  # decodes a huge photo at a fraction of its size
            if im.width * im.height > 40_000_000:
                return None
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
                im = im.convert("RGBA")
                flat = Image.new("RGB", im.size, "white")
                flat.paste(im, mask=im.getchannel("A"))
                im = flat
            else:
                im = im.convert("RGB")
            if max_size:
                im.thumbnail(max_size, Image.LANCZOS)
            out = io.BytesIO()
            im.save(out, "JPEG", quality=quality, optimize=True)
            return out.getvalue()
    except Exception:  # Pillow raises many unrelated types for damaged input
        return None


def to_png(data: bytes) -> bytes | None:
    try:
        with Image.open(io.BytesIO(data), formats=KINDS) as im:
            out = io.BytesIO()
            im.convert("RGB").save(out, "PNG")
            return out.getvalue()
    except Exception:
        return None


def height_of(data: bytes) -> int:
    """How tall a picture is, or 0 for something that isn't one."""
    try:
        with Image.open(io.BytesIO(data), formats=KINDS) as im:
            return im.height
    except Exception:
        return 0


def normalise_cover(data: bytes) -> bytes | None:
    """Covers are stored as JPEG, at most 1600x2560."""
    if data[:3] == b"\xff\xd8\xff" and len(data) < 1_500_000:
        try:
            with Image.open(io.BytesIO(data), formats=KINDS) as im:
                if im.mode == "RGB" and im.width <= 1600 and im.height <= 2560 and im.width >= 16:
                    im.load()
                    return data
        except Exception:
            return None
    return to_jpeg(data, (1600, 2560))
