"""`/_tk/img/<key>?w=<width>&fmt=<webp|jpeg>` on a business's host: a rendition of one of
its images, made on first request (the renditions code) and cached at the edge. The kit's
<Image> builds its `src` and `srcset` from IMAGE_WIDTHS (packages/base/src/image.tsx keeps the same
list; a test checks they agree)."""

import hashlib

from django.http import HttpResponse, HttpResponseNotFound, HttpResponseNotModified
from django.utils.http import parse_etags

from takeone_core.cache import tag_header
from takeone_core.themes.models import SiteTheme

from .images import KEY_RE, image_tag
from .limits import GENERAL, UNTAKEN
from .models import Media, RenditionSource
from .renditions import parse_spec, target_size

IMAGE_WIDTHS = [320, 640, 960, 1280, 1600, 1920, 2400]
DEFAULT_WIDTH = 1280
FORMATS = {"webp": "image/webp", "jpeg": "image/jpeg"}
DEFAULT_FORMAT = "webp"
# A module's photos and the stock photos: sites ask for them with `?v=` (the original's version:
# a rotate changes it), which is ignored here, so the long cache is safe; the ETag and the edge
# purge by tag are the backstop.
CACHE_CONTROL = "public, max-age=2592000"  # 30 days
# The library's pictures keep their address when another picture takes their place. So a browser
# asks each time (the ETag answers in a few bytes), and the edge, which is told, keeps them for
# a day, as it keeps the pages (themes.serve). `no-cache` would send every request here.
LIBRARY_CACHE_CONTROL = "public, max-age=0, s-maxage=86400"
# A photo that waits to be taken may become a library picture under the same key.
LIBRARY_POOLS = (GENERAL, *UNTAKEN)


def _width(value: str | None) -> int:
    """One of IMAGE_WIDTHS, else the default: any other width would be a new rendition
    stored for whoever asks."""
    try:
        width = int(value or "")
    except ValueError:
        return DEFAULT_WIDTH
    return width if width in IMAGE_WIDTHS else DEFAULT_WIDTH


def asked(request) -> tuple[int, str]:
    """The width and the format a request names (`w`, `fmt`), or the defaults."""
    fmt = request.GET.get("fmt")
    return _width(request.GET.get("w")), fmt if fmt in FORMATS else DEFAULT_FORMAT


def spec_of(width: int, fmt: str) -> str:
    return f"max-{width}x{width}|format-{fmt}"


def image(request, key: str) -> HttpResponse:
    """The rendition `max-{w}x{w}|format-{fmt}` of this business's image `key`; a key of
    another business (or none) is a 404, since the lookup runs in this schema."""
    media = Media.objects.filter(key=key).first() if KEY_RE.fullmatch(key) else None
    if media is None:
        return not_found()
    cache_control = LIBRARY_CACHE_CONTROL if media.pool in LIBRARY_POOLS else CACHE_CONTROL
    return rendition_response(request, media, image_tag(key), cache_control)


def public_photo(media: Media, *, alt: str, origin: str) -> dict:
    """takeone_core.contracts.media.public_photo."""
    base = f"{origin}/_tk/img/{media.key}"

    def at(box: int) -> str:
        return f"{base}?w={box}&fmt={DEFAULT_FORMAT}&v={media.version}"

    # A rendition fits a square of `w`, so an upright photo's is narrower than `w`: the
    # srcset names the picture's real width, or a browser would choose one too small.
    longest = max(media.width, media.height)
    sizes = [(at(w), round(media.width * w / longest)) for w in IMAGE_WIDTHS if w <= longest]
    sizes = sizes or [(at(DEFAULT_WIDTH), media.width)]  # smaller than every rendition
    return {
        "url": at(DEFAULT_WIDTH),
        "srcset": ", ".join(f"{url} {width}w" for url, width in sizes),
        "width": media.width,
        "height": media.height,
        "alt": alt,
        "focal": media.focal,
    }


def link_picture(media: Media) -> tuple[str, int, int]:
    """The picture for a link to a page (og:image), as (path, width, height): a JPEG, which every
    service takes. The kit's pages have the same (packages/base/src/head.ts)."""
    size = target_size(parse_spec(spec_of(DEFAULT_WIDTH, "jpeg")), (media.width, media.height))
    return f"/_tk/img/{media.key}?w={DEFAULT_WIDTH}&fmt=jpeg&v={media.version}", *size


def _has(request, etag: str) -> bool:
    """Whether who asks has this very answer. If-None-Match is a list, and an ETag in it is
    weak (`W/`) when something on the way compressed the answer."""
    sent = parse_etags(request.headers.get("If-None-Match", ""))
    return "*" in sent or etag in {each.removeprefix("W/") for each in sent}


def rendition_response(
    request, source: RenditionSource, tag: str, cache_control: str = CACHE_CONTROL
) -> HttpResponse:
    """The rendition of `source` the request asks for (`w`, `fmt`), made on first use, with
    the caching headers and the cache tags: the site's and `tag`."""
    width, fmt = asked(request)
    spec = spec_of(width, fmt)
    try:
        response = _answer(request, source, spec, FORMATS[fmt])
    except OSError:  # SourceImageIOError: the original is missing; or the rendition is
        # A replace or a rotate since `source` was read deleted that file: look once more.
        fresh = type(source).objects.filter(pk=source.pk).first()
        try:
            response = _answer(request, fresh, spec, FORMATS[fmt]) if fresh else not_found()
        except OSError:
            response = not_found()
    if response.status_code == 404:
        return response
    response["Cache-Control"] = cache_control
    response["X-Content-Type-Options"] = "nosniff"
    site = SiteTheme.objects.first()
    tags = [f"site-{site.id}"] if site is not None else []
    response["Cache-Tag"] = tag_header(*tags, tag)
    return response


def _answer(request, source: RenditionSource, spec: str, content_type: str) -> HttpResponse:
    rendition = source.get_rendition(spec)
    etag = '"' + hashlib.sha1(rendition.file.name.encode()).hexdigest()[:20] + '"'
    if _has(request, etag):
        response = HttpResponseNotModified()
    else:
        with rendition.file.storage.open(rendition.file.name, "rb") as file:
            response = HttpResponse(file.read(), content_type=content_type)
    response["ETag"] = etag
    return response


def not_found() -> HttpResponse:
    response = HttpResponseNotFound("Not found", content_type="text/plain; charset=utf-8")
    response["X-Content-Type-Options"] = "nosniff"
    return response
