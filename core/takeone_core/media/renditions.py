"""Resizing images for pages and model calls (Willow on Pillow).

A spec is one resize rule, optionally followed by an output format:

    max-WxH     scale down to fit inside WxH
    min-WxH     scale down until the image just covers WxH
    width-N     scale down to N wide
    height-N    scale down to N high
    ...|format-webp, |format-jpeg or |format-png

Images are never scaled up. Without a format, a rendition keeps the original's format
(a GIF becomes a PNG). Nothing is cropped here: a page crops around the image's focal
point itself (CSS `object-position`).
"""

import io
import re
from dataclasses import dataclass

from willow.image import Image as WillowImage
from willow.plugins.pillow import PillowImage

SPEC_RE = re.compile(
    r"^(?P<op>max|min)-(?P<w>\d{1,4})x(?P<h>\d{1,4})$|^(?P<side>width|height)-(?P<n>\d{1,4})$"
)
FORMATS = ("webp", "jpeg", "png")
JPEG_QUALITY = 85
WEBP_QUALITY = 80
_ORIGINAL_FORMATS = {"jpeg": "jpeg", "png": "png", "webp": "webp", "gif": "png"}
_EXT = {"jpeg": "jpg", "png": "png", "webp": "webp"}
_MODES = ("1", "L", "P", "RGB", "RGBA")


class InvalidSpec(ValueError):
    pass


@dataclass(frozen=True)
class Spec:
    spec: str  # normalised text, as stored on MediaRendition
    op: str  # max, min, width, height
    width: int  # 0 when the op doesn't constrain it
    height: int
    format: str | None  # webp, jpeg, png or None (the original's)


def parse_spec(text) -> Spec:
    if not isinstance(text, str):
        raise InvalidSpec("not a spec")
    rule, _, fmt = text.partition("|")
    match = SPEC_RE.match(rule)
    if match is None:
        raise InvalidSpec(f"unknown spec {text!r}")
    if fmt:
        if not fmt.startswith("format-") or fmt[len("format-") :] not in FORMATS:
            raise InvalidSpec(f"unknown format in {text!r}")
        fmt = fmt[len("format-") :]
    if match["op"]:
        op, width, height = match["op"], int(match["w"]), int(match["h"])
    else:
        op, n = match["side"], int(match["n"])
        width, height = (n, 0) if op == "width" else (0, n)
    if (op in ("max", "min") and (width < 1 or height < 1)) or max(width, height) < 1:
        raise InvalidSpec(f"empty size in {text!r}")
    return Spec(text, op, width, height, fmt or None)


def target_size(spec: Spec, size: tuple[int, int]) -> tuple[int, int]:
    """The size of an image of `size` once `spec` is applied (never larger)."""
    iw, ih = size
    if spec.op == "max":
        scale = min(spec.width / iw, spec.height / ih, 1.0)
    elif spec.op == "min":
        scale = min(max(spec.width / iw, spec.height / ih), 1.0)
    elif spec.op == "width":
        scale = min(spec.width / iw, 1.0)
    else:
        scale = min(spec.height / ih, 1.0)
    return max(round(iw * scale), 1), max(round(ih * scale), 1)


def render(original: bytes, text: str) -> tuple[bytes, int, int, str]:
    """Resize `original` (a stored, already cleaned image) for spec `text`: (encoded
    bytes, width, height, file extension)."""
    spec = parse_spec(text)
    opened = WillowImage.open(io.BytesIO(original))
    source_format = opened.format_name
    pillow = opened.get_pillow_image()
    if pillow.mode not in _MODES:  # 16-bit greys, LA, CMYK…: what every encoder takes
        pillow = pillow.convert("RGBA" if "A" in pillow.mode else "RGB")
    image = PillowImage(pillow)
    size = target_size(spec, image.get_size())
    if size != image.get_size():
        image = image.resize(size)

    fmt = spec.format or _ORIGINAL_FORMATS.get(source_format, "png")
    out = io.BytesIO()
    if fmt == "jpeg":
        if image.has_alpha():
            image = image.set_background_color_rgb((255, 255, 255))
        image.save_as_jpeg(out, quality=JPEG_QUALITY, progressive=True, apply_optimizers=False)
    elif fmt == "webp":
        image.save_as_webp(out, quality=WEBP_QUALITY, apply_optimizers=False)
    else:
        image.save_as_png(out, optimize=True, apply_optimizers=False)
    width, height = image.get_size()
    return out.getvalue(), width, height, _EXT[fmt]
