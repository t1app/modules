"""A business's site on its own host: the built pages and assets, read from storage.

- `/`, `/a/b/`: the published version's live output (`index.html`, `a/b/index.html`),
  edge-cached for a day and tagged `site-<id>` (a deploy purges the tag). With
  `?tk_preview=<token>`, the website's live preview instead (contracts.platform.live_page),
  never cached or indexed, framed by the editor only. Its scripts and its WebSocket are not
  Django's: HAProxy sends `/_tk/live/<key>/…` to the live preview service.
- A path no built page has but a parameter page (`/products/:slug/`) matches: the
  page's template (`products/__tk_param__/index.html`) filled by its module's filler
  (themes.fillers), tagged with the filler's cache tags too; what the filler doesn't
  know is the build's 404, tagged with the module's tag (`<module>-<id>`) so it is
  purged with the module's data. The template itself is never served as a page.
- What a link to a page shows (its og:url and og:image) names the host that was asked
  (fillers.with_address).
- `/admin` and what is below it is the panel (takeone_admin), never a page.
- `/assets/…`: the live output's hashed assets, immutable. A page a visitor's browser
  (or the edge) still holds from the previous deploy asks for that deploy's assets, so
  those are found too.

Build outputs are read through Django, never handed out as bucket URLs: the media
bucket stamps every object immutable for a year, which is wrong for page HTML.
"""

import re
import secrets

from django.apps import apps
from django.http import (
    HttpResponse,
    HttpResponseNotFound,
    HttpResponsePermanentRedirect,
)
from django.utils.html import escape
from django.views.decorators.csrf import csrf_exempt

from takeone_core.cache import tag_header
from takeone_core.contracts.platform import is_online, live_page
from takeone_core.tenancy.context import current_tenant

from . import fillers
from .builds import content_type, output_path_ok, read_output
from .csp import ASSET_CSP, platform_origins, site_csp, style_hash
from .models import SiteTheme, SiteVersion
from .preview import PARAM, opens_preview
from .project import PARAM as PATH_PARAM
from .project import PARAM_TEMPLATE_SEGMENT, param_pages, site_name, template_file

PUBLISHED_CACHE_CONTROL = "public, max-age=0, s-maxage=86400"
ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"
NOT_FOUND_PAGE = "404.html"  # every build pre-renders its 404 page here
# Of every page with the website's own code. The panel's page has another one (takeone_admin.views),
# so a page that opens the panel as a window has no hold of it. Django's own, the same on both,
# would leave it one.
OPENER_POLICY = "same-origin-allow-popups"
RESERVED = "/_tk/"  # take.one's own paths on the site's host, never a page

# What stands in the live preview's page for its nonce (packages/kit/build/live.ts).
LIVE_NONCE = b"__TK_NONCE__"
WAITING_HTML = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="robots" content="noindex"><meta http-equiv="refresh" content="2">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>Preview</title></head><body><p>The preview isn't ready yet. Trying again…</p>"
    "</body></html>"
)
_HEAD = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)


def html_path(url_path: str) -> str | None:
    """The output file of a page URL: `/` is `index.html`, `/a/b/` is `a/b/index.html`.
    None for anything else (a path without its trailing slash, a file name, an unsafe
    part); `serve_page` redirects the slash-less page paths."""
    if not url_path.startswith("/") or not url_path.endswith("/"):
        return None
    inner = url_path.strip("/")
    if not inner:
        return "index.html" if url_path == "/" else None
    name = f"{inner}/index.html"
    return name if url_path == f"/{inner}/" and output_path_ok(name) else None


def _slashless_page(url_path: str) -> bool:
    """A page path missing its trailing slash (`/about`): its last part has no dot."""
    last = url_path.rsplit("/", 1)[-1]
    return bool(last) and "." not in last and html_path(url_path + "/") is not None


@csrf_exempt  # it changes nothing: any other method than GET and HEAD is a 404
def serve_page(request, path: str = "") -> HttpResponse:
    """A page of the published build, or the live preview (`?tk_preview=`).
    Before the first deploy the home page is "Coming soon" and other paths are 404s. While the
    website is offline (contracts.platform.is_online) every page says that it takes a break."""
    if request.method not in ("GET", "HEAD"):
        return _not_found(request)
    url_path = request.path_info
    if url_path.startswith(RESERVED):
        return _not_found(request)
    name = html_path(url_path)
    if name is None and _slashless_page(url_path):
        query = request.META.get("QUERY_STRING", "")
        redirect = HttpResponsePermanentRedirect(
            request.path + "/" + (f"?{query}" if query else "")
        )
        if PARAM in request.GET:  # a preview's: not cached, the token not passed on
            redirect["Cache-Control"] = "no-store"
            redirect["Referrer-Policy"] = "no-referrer"
        return redirect
    site = _site()
    if site is None:  # not set up (yet): nothing to show
        return _not_found(request)
    if PARAM in request.GET:
        return _live_page(request)
    version = site.published_version
    if version is None or not version.published_prefix:
        return coming_soon_response() if name == "index.html" else _not_found(request)
    if not is_online(current_tenant()):
        return taking_a_break_response()
    response = _page(version, name, request)
    response["Cache-Control"] = PUBLISHED_CACHE_CONTROL
    tags = [tag.replace("{id}", str(site.id)) for tag in getattr(response, "tk_tags", [])]
    response["Cache-Tag"] = tag_header(f"site-{site.id}", *tags)
    return response


def _site() -> SiteTheme | None:
    return SiteTheme.objects.first()


def _param_match(version: SiteVersion, url_path: str):
    """(the parameter page `url_path` matches, its slug), or None."""
    try:
        pages = param_pages(version.files)
    except ValueError:
        return None
    segments = url_path.strip("/").split("/")
    for page in pages:
        pattern = page.path.strip("/").split("/")
        if len(pattern) != len(segments):
            continue
        if all(p == s for p, s in zip(pattern, segments, strict=True) if p != PATH_PARAM):
            return page, segments[pattern.index(PATH_PARAM)]
    return None


def _filled(version: SiteVersion, request):
    """(the filled page, its cache tags) for a parameter page's address; (None, tags) when
    a parameter page matches but its module has nothing there; None when none matches."""
    match = _param_match(version, request.path_info)
    if match is None:
        return None
    page, slug = match
    miss = (None, [f"{page.module_name}-{{id}}"])
    fill_for = fillers.filler(page.module)
    if fill_for is None:
        return miss
    with fillers.origin_set(fillers.request_origin(request)):
        fill = fill_for(slug)
    if fill is None:
        return miss
    template = read_output(version.published_prefix, template_file(page.path))
    if template is None:
        return miss
    path, name = page.path.replace(PATH_PARAM, slug), site_name(version.files)
    filled = fillers.fill_page(template, fill, slug, path=path, site_name=name)
    return filled, list(fill.cache_tags)


def _page(version: SiteVersion, name: str | None, request) -> HttpResponse:
    """`name` of the version's output, else a parameter page filled at serve time, else the
    build's 404 page (status 404), else a plain 404. Every one carries the site's policy;
    `response.tk_tags` holds the extra cache tags (`{id}` for the site's id)."""
    prefix = version.published_prefix
    template = name is not None and PARAM_TEMPLATE_SEGMENT in name.split("/")
    data = read_output(prefix, name) if name and not template else None
    status = 200
    tags: list[str] = []
    if data is None and name and not template:
        filled = _filled(version, request)
        if filled is not None:
            data, tags = filled
    if data is None:
        data, status = read_output(prefix, NOT_FOUND_PAGE), 404
    if data is None:
        return _not_found(request)
    data = fillers.with_address(data, fillers.request_origin(request))
    response = HttpResponse(data, status=status, content_type=content_type(".html"))
    response["Content-Security-Policy"] = site_csp(request, preview=False)
    response["Cross-Origin-Opener-Policy"] = OPENER_POLICY
    response["X-Content-Type-Options"] = "nosniff"
    response.tk_tags = tags
    return response


def _not_found(request) -> HttpResponse:
    """A plain 404 (no build's own 404 page to show)."""
    response = HttpResponseNotFound("Not found", content_type="text/plain; charset=utf-8")
    response["Content-Security-Policy"] = site_csp(request, preview=False)
    response["Cross-Origin-Opener-Policy"] = OPENER_POLICY
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _live_page(request) -> HttpResponse:
    """The live preview at any address of the website: one page, which the kit draws for the
    address it is at. Without it (it starts, every place is taken, the service is down), a page
    that asks again by itself; a 503, so that an open preview that lost its connection waits
    too (sitebuild/runtime/skeleton/_tk/live.ts)."""
    if not opens_preview(request.GET[PARAM]):  # bad, expired or another website's
        return _preview(request, _not_found(request))
    html = live_page()
    if html is None:
        response = HttpResponse(WAITING_HTML, status=503)
        response["Retry-After"] = "2"
        return _preview(request, response)
    nonce = secrets.token_urlsafe(16)
    html = _with_platform_meta(html, request).replace(LIVE_NONCE, nonce.encode())
    return _preview(request, HttpResponse(html, content_type=content_type(".html")), nonce)


def _with_platform_meta(data: bytes, request) -> bytes:
    """`<meta name="tk-platform" content="<platform origins>">` at the start of <head>:
    the origins the kit's preview bridge may talk to (Task 19), which differ per
    environment."""
    origins = escape(" ".join(platform_origins(request)))
    meta = f'<meta name="tk-platform" content="{origins}">'
    text = data.decode("utf-8", errors="replace")
    match = _HEAD.search(text)
    at = match.end() if match else 0
    return (text[:at] + meta + text[at:]).encode("utf-8")


def _preview(request, response: HttpResponse, nonce: str = "") -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex"
    response["Referrer-Policy"] = "no-referrer"  # the token is in the URL
    response["Content-Security-Policy"] = site_csp(request, preview=True, nonce=nonce)
    response["Cross-Origin-Opener-Policy"] = OPENER_POLICY
    response["X-Content-Type-Options"] = "nosniff"
    return response


def serve_live_asset(request, path: str) -> HttpResponse:
    """`/assets/<path>` of the published live output, else of the previous deploy's
    (a page cached before the last deploy still asks for its own assets)."""
    site = _site()
    if site is None:
        return _asset_not_found()
    name = "assets/" + path
    data = None
    for version in _live_versions(site):
        data = read_output(version.published_prefix, name)
        if data is not None:
            break
    if data is None:
        return _asset_not_found()
    response = _file(data, name, request)
    response["Cache-Control"] = ASSET_CACHE_CONTROL
    response["Cache-Tag"] = f"site-{site.id}"
    return response


def _live_versions(site: SiteTheme):
    """The published version, then (looked up only when needed) the previous deploy's."""
    published = site.published_version
    if published is None:
        return
    yield published
    try:  # the deploy log is the platform's (sites.PublishRecord)
        records = apps.get_model("takeone_sites", "PublishRecord").objects
    except LookupError:
        return
    previous = (
        records.exclude(version_number=published.number)
        .order_by("-created_at", "-pk")
        .values_list("version_number", flat=True)
        .first()
    )
    if previous is not None:
        earlier = SiteVersion.objects.filter(site=site, number=previous).first()
        if earlier is not None and earlier.published_prefix:
            yield earlier


def _file(data: bytes, name: str, request) -> HttpResponse:
    """An asset. A script carries the site's policy, anything else the strict asset policy: an
    SVG or HTML file opened directly runs no script (final review, Important 2)."""
    kind = content_type(name)
    response = HttpResponse(data, content_type=kind)
    response["X-Content-Type-Options"] = "nosniff"
    is_script = kind.split(";")[0].strip() == "text/javascript"
    response["Content-Security-Policy"] = (
        site_csp(request, preview=False) if is_script else ASSET_CSP
    )
    return response


def _asset_not_found() -> HttpResponse:
    response = HttpResponseNotFound("Not found", content_type="text/plain; charset=utf-8")
    response["X-Content-Type-Options"] = "nosniff"
    return response


COMING_SOON_CSS = "body{font-family:system-ui,sans-serif;text-align:center;padding:20vh 1rem}"


def coming_soon_response() -> HttpResponse:
    """The plain page of a business with nothing published (or still being set up)."""
    response = _plain_page("Coming soon", 200)
    response["X-Robots-Tag"] = "noindex"
    return response


BACK_IN_S = 24 * 60 * 60  # when search engines are told to ask again


def taking_a_break_response() -> HttpResponse:
    """Every page of a website that is offline. A 503, so that search engines keep what they know
    of it and come back."""
    response = _plain_page("This website is taking a break", 503)
    response["Retry-After"] = str(BACK_IN_S)
    return response


def _plain_page(heading: str, status: int) -> HttpResponse:
    noindex = '<meta name="robots" content="noindex">' if status == 200 else ""
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"{noindex}"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{heading}</title><style>{COMING_SOON_CSS}</style></head>"
        f"<body><h1>{heading}</h1></body></html>"
    )
    response = HttpResponse(html, status=status)
    response["Content-Security-Policy"] = site_csp(
        preview=False, style_hashes=(style_hash(COMING_SOON_CSS),)
    )
    response["Cache-Control"] = "no-store"
    return response
