"""Image uploads: check, clean and store them as `Media`.

Every upload is decoded once and re-encoded, which drops EXIF (GPS included), XMP,
comments and text chunks; only the colour profile is kept. HEIC and AVIF become JPEG
(PNG when they have transparency). Animated GIF/WebP keep their first frame only:
renditions (media.renditions) are made with Pillow, which renders the first frame
anyway.
"""

import hashlib
import io
import math
import re
from pathlib import Path

from django.conf import settings
from django.core.files.images import ImageFile
from django.db import connection, transaction
from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from takeone_core.cache import forget
from takeone_core.contracts.modules import media_changed

from . import limits
from .models import Media, RenditionSource, SourceImageIOError

register_heif_opener()

DISPLAY_SPEC = "max-2400x2400|format-webp"  # what the app shows (display_url)
VISION_SPEC = "max-1568x1568|format-jpeg"  # what model calls get (vision_bytes)
KEY_RE = re.compile(r"m/[A-Za-z0-9]{16}")
# The same as a whole word of a text: how a site's files name an image. The build decides by it
# which images a site has.
KEY_IN_TEXT_RE = re.compile(rf"(?<![A-Za-z0-9]){KEY_RE.pattern}(?![A-Za-z0-9])")

ACCEPTED_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "AVIF", "HEIF")
_CONVERTED = {"AVIF", "HEIF"}  # stored as JPEG (or PNG with alpha)
_MIME = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}
_EXT = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}
# Modes each output format stores as is; anything else is converted.
_MODES = {
    "JPEG": {"L", "RGB"},
    "PNG": {"1", "L", "LA", "P", "RGB", "RGBA", "I;16"},
    "WEBP": {"RGB", "RGBA"},
    "GIF": {"L", "P"},
}


class MediaRejected(ValueError):
    """The upload isn't stored. The message is short and safe to show the owner."""


def ingest(upload, *, alt: str = "", pool: str = "general", max_pixels: int | None = None) -> Media:
    """Store an uploaded image in the current business's media library, in `pool`
    (whose limits it counts against).

    Runs inside the business's schema. Refuses files over MEDIA_MAX_BYTES before
    decoding anything, and images over MEDIA_MAX_PIXELS before decoding pixels. With
    `max_pixels`, or that of the pool's rule, a bigger image is stored resized to fit it.
    Makes the display and vision renditions straight away.
    """
    media = prepare(upload, alt=alt, pool=pool, max_pixels=max_pixels)
    media.save()
    make_renditions(media)
    return media


def prepare(
    upload, *, alt: str = "", pool: str = "general", max_pixels: int | None = None
) -> Media:
    """`ingest`'s first half: the upload checked and cleaned into an unsaved `Media`
    (its `file_size` is the stored size). Decoding is the slow part, so a caller that
    saves inside its own transaction (and so holds the upload lock until it commits)
    prepares first, saves in the transaction, and calls `make_renditions` after."""
    if max_pixels is None and (rule := limits.rule_of(pool)) is not None:
        max_pixels = rule.max_pixels
    media = Media(title=(Path(upload.name or "").stem or "Image")[:255], alt=alt[:255], pool=pool)
    fill(media, upload, max_pixels=max_pixels)
    return media


def fill(image: RenditionSource, upload, *, max_pixels: int | None = None) -> None:
    """The upload, checked and cleaned (cleaned_file), as the unsaved `image`'s file, with
    the fields that describe it. Raises MediaRejected."""
    image.file, image.mime, focal = cleaned_file(upload, image.stem, max_pixels=max_pixels)
    image.focal_x, image.focal_y = focal or (None, None)
    content = image.file.read()
    image.file.seek(0)
    image.file_size = len(content)
    image.file_hash = hashlib.sha1(content).hexdigest()
    image.width, image.height = image.file.width, image.file.height


FOCAL_SIDE = 256  # the copy the focal point is found in: at most this on its long side
FOCAL_MIN, FOCAL_MAX = 0.1, 0.9
FOCAL_TURNS = {
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def focal_point(img: Image.Image) -> tuple[float, float] | None:
    """Where an image's detail is: the centroid of the edge energy of a greyscale copy at
    most FOCAL_SIDE px on its long side, as fractions of the width and height, each
    clamped to 0.1-0.9. None for an image with no edges at all (it is shown cropped
    around its centre). Plain Pillow and deterministic."""
    if img.mode not in ("L", "RGB", "RGBA", "LA"):
        img = img.convert("RGB")
    grey = img.reduce(max(1, max(img.size) // FOCAL_SIDE)).convert("L")  # small before grey
    w, h = grey.size
    if w < 2 or h < 2:
        return None
    across = ImageChops.difference(grey.crop((0, 0, w - 1, h - 1)), grey.crop((1, 0, w, h)))
    down = ImageChops.difference(grey.crop((0, 0, w - 1, h - 1)), grey.crop((0, 1, w - 1, h)))
    energy = ImageChops.add(across, down)
    columns = list(energy.resize((w - 1, 1), Image.Resampling.BOX).tobytes())
    rows = list(energy.resize((1, h - 1), Image.Resampling.BOX).tobytes())
    total = sum(columns)
    if total == 0:
        return None

    def centre(sums, n):
        return sum((i + 1) * v for i, v in enumerate(sums)) / sum(sums) / n

    x, y = centre(columns, w), centre(rows, h)
    return (
        round(min(max(x, FOCAL_MIN), FOCAL_MAX), 4),
        round(min(max(y, FOCAL_MIN), FOCAL_MAX), 4),
    )


def image_tag(key: str) -> str:
    """The edge cache tag of one image's responses (serve.py adds it to its Cache-Tag)."""
    return "img-" + key[2:]


def adjust(
    media: Media,
    *,
    focal_x: float | None = None,
    focal_y: float | None = None,
    rotate: int = 0,
) -> Media:
    """Move `media`'s focal point (each coordinate clamped to 0.1-0.9; one not
    given stays, the middle when the image had no point) and/or turn its
    original clockwise by `rotate` degrees (90, 180 or 270; the focal point turns with it;
    the original is rewritten once, and a lossy format is re-encoded at quality 90 like
    every stored original). A rotate drops the renditions, made again on the next request
    under new file names; a focal point changes none, since the pages crop around it
    themselves (CSS `object-position`). Raises SourceImageIOError when the original can't
    be read or decoded.

    The media row is locked, so a rendition being made meanwhile (create_rendition) sees
    the change and is made again. The old original is deleted once the change commits (a
    failure keeps it, and the new file written is deleted), and a rotate tells the edge
    to forget the image (cache.forget). Either change is announced then
    (contracts.modules.media_changed), for the modules whose cached answers show the image."""
    if rotate not in (0, *FOCAL_TURNS):
        raise ValueError("rotate is 0, 90, 180 or 270")
    written = None
    try:
        with transaction.atomic():
            list(Media.objects.select_for_update().filter(pk=media.pk))  # the lock
            media.refresh_from_db()
            old = media.file.name
            if rotate:
                written = _rotate(media, rotate)
            _point(media, focal_x, focal_y)
            media.save()
            # After the commit nothing may raise: the change is done, and the handler below
            # would delete the file the row now has. So every hook is robust (Django logs its
            # error), and who shows the image is told before a file is deleted.
            transaction.on_commit(
                lambda: media_changed.send(sender=Media, key=media.key), robust=True
            )
            if rotate:
                forget([image_tag(media.key)], twice=True)
                media.drop_renditions()
                storage = media.file.storage
                transaction.on_commit(lambda: storage.delete(old), robust=True)
    except BaseException:
        if written:
            media.file.storage.delete(written)
        raise
    return media


def _point(media: Media, focal_x: float | None, focal_y: float | None) -> None:
    """The focal point moved to what is given (the row not saved)."""
    if focal_x is not None:
        media.focal_x = min(max(focal_x, FOCAL_MIN), FOCAL_MAX)
    if focal_y is not None:
        media.focal_y = min(max(focal_y, FOCAL_MIN), FOCAL_MAX)
    if focal_x is not None or focal_y is not None:  # an image with no point yet
        media.focal_x = 0.5 if media.focal_x is None else media.focal_x
        media.focal_y = 0.5 if media.focal_y is None else media.focal_y


def turned_copy(
    media: Media, rotate: int, *, focal_x: float | None = None, focal_y: float | None = None
) -> Media:
    """`adjust` with a `rotate`, as a new image of the same pool and description, saved within
    the pool's limits (raises limits.UploadLimited): `media` stays as it is. Its renditions are
    the caller's to make (make_renditions). Raises SourceImageIOError."""
    if rotate not in FOCAL_TURNS:
        raise ValueError("rotate is 90, 180 or 270")
    same = ("title", "alt", "pool", "mime", "focal_x", "focal_y")
    copy = Media(**{name: getattr(media, name) for name in same}, file=media.file.name)
    written = _rotate(copy, rotate)  # read from `media`'s file, written under the copy's name
    try:
        _point(copy, focal_x, focal_y)
        copy.save()
    except BaseException:
        copy.file.storage.delete(written)
        raise
    return copy


def _rotate(media: Media, degrees: int) -> str:
    """Rewrite `media`'s original turned clockwise (its row not saved; the old file not
    deleted): the new file's name."""
    try:
        with media.file.storage.open(media.file.name, "rb") as f:
            source = f.read()
        img = Image.open(io.BytesIO(source))
        fmt = img.format
        img.load()
    except Exception as e:  # missing, or not an image any more
        raise SourceImageIOError(f"can't read {media.file.name}") from e
    icc_profile, transparency = img.info.get("icc_profile"), img.info.get("transparency")
    turned = img.transpose(FOCAL_TURNS[degrees])
    content = _encode(turned, fmt, icc_profile, transparency)
    if media.focal_x is not None and media.focal_y is not None:
        x, y = media.focal_x, media.focal_y
        media.focal_x, media.focal_y = {90: (1 - y, x), 180: (1 - x, 1 - y), 270: (y, 1 - x)}[
            degrees
        ]
    media.file.save(f"{media.key[2:]}.{_EXT[fmt]}", ImageFile(io.BytesIO(content)), save=False)
    media.width, media.height = turned.size
    media.file_size = len(content)
    media.file_hash = hashlib.sha1(content).hexdigest()
    return media.file.name


def make_renditions(media: Media) -> None:
    """The display and vision renditions of a saved `media`."""
    media.get_renditions(DISPLAY_SPEC, VISION_SPEC)


def cleaned_file(
    upload, stem: str, max_pixels: int | None = None
) -> tuple[ImageFile, str, tuple[float, float] | None]:
    """The upload checked and re-encoded without metadata: (`<stem>.<ext>` file, mime,
    focal point), the focal point found in the one decode (`focal_point`).
    With `max_pixels`, a bigger image is first resized to fit it (aspect kept), so it
    is still encoded once.

    Raises MediaRejected. ingest() and Media.save (for a raw file) use it.
    """
    content, fmt, _size, focal = _clean(_read_capped(upload), max_pixels)
    return ImageFile(io.BytesIO(content), name=f"{stem}.{_EXT[fmt]}"), _MIME[fmt], focal


def vision_bytes(media: RenditionSource) -> bytes:
    """The image as sent to a model: JPEG, at most 1568 px on the long side."""
    rendition = media.get_rendition(VISION_SPEC)
    with rendition.file.storage.open(rendition.file.name, "rb") as f:
        return f.read()


def display_url(key) -> str:
    """URL of the display rendition of the current business's media `key`, else ""."""
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        return ""
    if getattr(connection, "schema_name", None) == "public":
        return ""  # the platform has no media
    media = Media.objects.filter(key=key).first()
    if media is None:
        return ""
    try:
        return media.get_rendition(DISPLAY_SPEC).url
    except SourceImageIOError:  # original missing from storage: a broken image, not a 500
        return ""


def _read_capped(upload) -> bytes:
    limit = settings.MEDIA_MAX_BYTES
    if upload.size is not None and upload.size > limit:
        raise MediaRejected("too large")
    upload.seek(0)
    data = upload.read(limit + 1)
    if len(data) > limit:
        raise MediaRejected("too large")
    return data


def _fit(size: tuple[int, int], max_pixels: int) -> tuple[int, int]:
    """The largest size with `size`'s aspect (to a pixel) within `max_pixels`."""
    width, height = size
    scale = math.sqrt(max_pixels / (width * height))
    new_width = max(math.floor(width * scale), 1)
    new_height = max(round(new_width * height / width), 1)
    while new_width * new_height > max_pixels and new_width > 1:
        new_width -= 1
        new_height = max(round(new_width * height / width), 1)
    return new_width, new_height


def _clean(
    data: bytes, max_pixels: int | None = None
) -> tuple[bytes, str, tuple[int, int], tuple[float, float] | None]:
    """Decode, check, fit within `max_pixels` and re-encode without metadata: (bytes,
    output format, size, focal point)."""
    try:
        img = Image.open(io.BytesIO(data), formats=ACCEPTED_FORMATS)
        if img.width * img.height > settings.MEDIA_MAX_PIXELS:
            raise MediaRejected("too many pixels")
        img.seek(0)
        img.load()
        source_format = img.format
        ImageOps.exif_transpose(img, in_place=True)  # no full-size copy
    except MediaRejected:
        raise
    except Image.DecompressionBombError as e:
        raise MediaRejected("too many pixels") from e
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError) as e:
        raise MediaRejected("not a supported image") from e

    has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
    fmt = ("PNG" if has_alpha else "JPEG") if source_format in _CONVERTED else source_format
    icc_profile = img.info.get("icc_profile")
    transparency = img.info.get("transparency")

    resize = bool(max_pixels) and img.width * img.height > max_pixels
    if img.mode not in _MODES[fmt]:
        img = img.convert("RGBA" if has_alpha and fmt != "JPEG" else "RGB")
        transparency = None
    elif not resize:  # resizing below makes the new image: no full-size copy first
        img = img.copy()
    if resize:
        img = img.resize(_fit(img.size, max_pixels), Image.Resampling.LANCZOS)
    focal = focal_point(img)
    return _encode(img, fmt, icc_profile, transparency), fmt, img.size, focal


def _encode(img: Image.Image, fmt: str, icc_profile, transparency) -> bytes:
    """`img` encoded as `fmt` with the colour profile and transparency, no other metadata."""
    img.info = {}  # nothing from the source's metadata reaches the encoder
    options = {}
    if icc_profile:
        options["icc_profile"] = icc_profile
    if fmt in ("JPEG", "WEBP"):
        options["quality"] = 90
    if transparency is not None and fmt in ("PNG", "GIF"):
        options["transparency"] = transparency
    out = io.BytesIO()
    img.save(out, format=fmt, **options)
    return out.getvalue()
