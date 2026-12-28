"""Bounded in-memory image decoding and comparison for OneBot image segments."""

from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageChops, ImageOps

MAX_PIXELS = 16_000_000
MAX_ANIMATION_PIXELS = 120_000_000
SIZE = 64
BLOCK = 8
CHANNELS = 3


class InvalidImage(ValueError):
    """Only fixed, non-sensitive failure reasons belong here."""


@dataclass(frozen=True)
class ImageKey:
    digest: str = field(repr=False)
    aspect: float = field(default=0, compare=False)
    pixels: bytes = field(default=b"", compare=False, repr=False)


def fingerprint(data: BytesIO) -> ImageKey:
    """Verify the image before accepting even an exact match."""
    digest = sha256(data.getbuffer()).hexdigest()
    try:
        formats = ("JPEG", "PNG", "GIF", "WEBP", "BMP")
        if ".avif" in Image.registered_extensions():
            formats += ("AVIF",)
        with Image.open(data, formats=formats) as image:
            if image.width * image.height > MAX_PIXELS:
                raise InvalidImage("图片像素超限")
            image.load()
            if getattr(image, "is_animated", False):
                # Decode each frame within a bounded budget. Do not compare first frames.
                total = image.width * image.height
                for index in range(1, 501):
                    try:
                        image.seek(index)
                    except EOFError:
                        return ImageKey(digest)
                    area = image.width * image.height
                    total += area
                    if area > MAX_PIXELS or total > MAX_ANIMATION_PIXELS:
                        raise InvalidImage("动图像素超限")
                    image.load()
                raise InvalidImage("动图帧数超限")
            ImageOps.exif_transpose(image, in_place=True)
            aspect = image.width / image.height
            if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                rgb = Image.new("RGB", image.size, "white")
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            else:
                rgb = image.convert("RGB")
            thumb = rgb.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
            return ImageKey(digest, aspect, thumb.tobytes())
    except InvalidImage:
        raise
    except (
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        IndexError,
        TypeError,
        Image.DecompressionBombError,
    ) as exc:
        raise InvalidImage("图片解码失败") from exc


def similar(left: ImageKey, right: ImageKey) -> bool:
    if left == right:
        return True
    if not left.pixels or not right.pixels:
        return False
    if max(left.aspect, right.aspect) > 1.02 * min(left.aspect, right.aspect):
        return False
    if left.pixels == right.pixels:
        return True
    a = Image.frombytes("RGB", (SIZE, SIZE), left.pixels)
    b = Image.frombytes("RGB", (SIZE, SIZE), right.pixels)
    diff = ImageChops.difference(a, b).tobytes()
    if sum(diff) > 3.5 * len(diff):
        return False
    # A changed caption can have a tiny effect on the overall mean.
    stride = SIZE * CHANNELS
    width = BLOCK * CHANNELS
    for top in range(0, len(diff), BLOCK * stride):
        for x in range(0, stride, width):
            offset = top + x
            error = sum(
                sum(diff[i : i + width])
                for i in range(offset, offset + BLOCK * stride, stride)
            )
            if error > 21 * BLOCK * width:
                return False
    return True
