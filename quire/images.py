"""Cover and picture handling."""
from __future__ import annotations

import io
import threading

from PIL import Image, ImageFile, ImageOps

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


def too_much(data: bytes, most: int = 8_000_000) -> tuple[int, int] | None:
    """The size to bring a picture down to when a Kindle could choke on it: too many pixels to unpack, too large a file, or
    the colours of a printing press. None for one that can go as it is."""
    try:
        with Image.open(io.BytesIO(data), formats=KINDS) as im:
            shrink = min(1.0, (most / (im.width * im.height)) ** .5)
            if len(data) > 5_000_000:
                shrink = min(shrink, 2560 / max(im.size))
            if shrink < 1 or len(data) > 5_000_000 or im.mode == "CMYK":
                return max(1, int(im.width * shrink)), max(1, int(im.height * shrink))
    except Exception:  # noqa: BLE001 - Pillow raises many kinds for a damaged picture
        pass
    return None


def for_kindle(data: bytes) -> bytes | None:
    """A picture that any Kindle opens: as it is when it is sound, else made again. None when nothing can be shown of it."""
    kind = sniff_image(data)
    if not kind:
        return None
    size, whole, moving = None, False, False
    try:
        with Image.open(io.BytesIO(data), formats=KINDS) as im:
            size = im.size
            if im.width * im.height <= LARGEST:
                im.load()
                whole, moving = True, getattr(im, "n_frames", 1) > 1
    except Exception:  # noqa: BLE001 - Pillow raises many kinds for a damaged picture
        pass
    if size is None or size[0] * size[1] > LARGEST and kind[0] != "jpg":
        return None
    limit = too_much(data)
    if whole and not limit and not moving and kind[0] in ("jpg", "png", "gif"):
        return data
    if whole or size[0] * size[1] > LARGEST:
        return to_jpeg(data, limit or (2560, 2560), most=LARGEST)
    with _lenient:  # the rest of a picture that breaks off is grey
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        try:
            return to_jpeg(data, limit or size, most=LARGEST)
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = False


LARGEST = 80_000_000  # pixels
_lenient = threading.Lock()


def to_jpeg(data: bytes, max_size: tuple[int, int] | None = None, quality: int = 88, most: int = 40_000_000) -> bytes | None:
    """Re-encode any image as an RGB JPEG no larger than max_size. None if unreadable."""
    try:
        with Image.open(io.BytesIO(data), formats=KINDS) as im:
            if im.format == "JPEG" and max_size:
                im.draft(None, max_size)  # decodes a huge photo at a fraction of its size
            if im.width * im.height > most:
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


def on_a_card(data: bytes, size: tuple[int, int] = (900, 720)) -> bytes | None:
    """A website's icon in the middle of a picture in its own colour. Filling the picture with it would cut it off and blur it."""
    try:
        with Image.open(io.BytesIO(data), formats=(*KINDS, "ICO")) as im:
            if im.width * im.height > 40_000_000 or min(im.size) < 16:
                return None
            im = im.convert("RGBA")
            edge = [im.getpixel(p) for p in ((0, 0), (im.width - 1, 0), (0, im.height - 1), (im.width - 1, im.height - 1))]
            solid = all(e[3] > 250 for e in edge) and max(max(e[n] for e in edge) - min(e[n] for e in edge) for n in range(3)) < 24
            if solid:
                back = tuple(sum(e[n] for e in edge) // 4 for n in range(3))
            else:  # a pale tint of what is drawn on it
                n, small = [0, 0, 0, 0], im.resize((24, 24), Image.BOX)
                for r, g, b, a in small.getdata():
                    n = [n[0] + r * a, n[1] + g * a, n[2] + b * a, n[3] + a]
                mean = [c / n[3] for c in n[:3]] if n[3] else [200, 200, 200]
                light = sum(mean) / 3 > 170
                back = tuple(int(c * .22 + 14) if light else int(c * .16 + 255 * .84) for c in mean)
            side = int(size[1] * .5) if min(im.size) >= 100 else min(int(size[1] * .3), min(im.size) * 5)
            scale = side / max(im.size)
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
            card = Image.new("RGB", size, back)
            card.paste(im, ((size[0] - im.width) // 2, (size[1] - im.height) // 2), im)
            out = io.BytesIO()
            card.save(out, "JPEG", quality=88, optimize=True)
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
