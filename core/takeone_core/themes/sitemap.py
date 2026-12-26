"""`/sitemap.xml` on a business's host: the published version's pages (not its drafts, its
parameter pages, those marked `noindex`, nor the places on `/` of a
single-page website), then each registered source's addresses
(themes.fillers `register_sitemap`, e.g. the shop's live products and categories under its
current prefixes), as absolute URLs on the site's origin, at most MAX_URLS. A 404 before the
first deploy. Cached at the edge like the pages, tagged with the site's tag and each
source's (purged with its data)."""

from datetime import datetime
from xml.sax.saxutils import escape

from django.http import HttpResponse, HttpResponseNotFound

from takeone_core.cache import tag_header
from takeone_core.contracts.modules import is_enabled
from takeone_core.contracts.platform import is_online
from takeone_core.tenancy.context import current_tenant

from . import fillers
from .models import SiteTheme
from .project import pages_json
from .serve import PUBLISHED_CACHE_CONTROL, taking_a_break_response

MAX_URLS = 50_000


def _entry(url: str, modified: datetime | None) -> str:
    lastmod = f"<lastmod>{modified.date().isoformat()}</lastmod>" if modified else ""
    return f"<url><loc>{escape(url)}</loc>{lastmod}</url>"


def _module_on(module: str | None) -> bool:
    """A module's page is listed only while the module is on (off, it is left out of
    the live build too)."""
    if module is None:
        return True
    try:
        return is_enabled(module)
    except KeyError:
        return False


def _not_found() -> HttpResponse:
    response = HttpResponseNotFound("Not found", content_type="text/plain; charset=utf-8")
    response["X-Content-Type-Options"] = "nosniff"
    return response


def serve_sitemap(request) -> HttpResponse:
    if request.method not in ("GET", "HEAD"):
        return _not_found()
    site = SiteTheme.objects.first()
    version = site.published_version if site else None
    if version is None or not version.published_prefix:
        return _not_found()
    if not is_online(current_tenant()):
        return taking_a_break_response()
    origin = fillers.request_origin(request)
    try:
        listed = pages_json(version.files)
        places = {page.path for page in listed.one_page}  # parts of /, which is listed
        pages = [page for page in listed.pages if page.path not in places]
    except ValueError:
        pages = []
    entries = [
        _entry(origin + page.path, version.created_at)
        for page in pages
        if page.status == "published"
        and not page.is_param
        and not page.noindex
        and _module_on(page.module_name)
    ]
    tags = [f"site-{site.pk}"]
    for source in fillers.sitemap_sources():
        tags += [tag.replace("{id}", str(site.pk)) for tag in source.tags]
        room = MAX_URLS - len(entries)
        if room <= 0:  # at the cap: no further source is asked
            continue
        with fillers.origin_set(origin):
            for path, modified in list(source.fn(room))[:room]:
                entries.append(_entry(origin + path, modified))
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(entries[:MAX_URLS])
        + "\n</urlset>\n"
    )
    response = HttpResponse(body, content_type="application/xml; charset=utf-8")
    response["Cache-Control"] = PUBLISHED_CACHE_CONTROL
    response["Cache-Tag"] = tag_header(*dict.fromkeys(tags))
    response["X-Content-Type-Options"] = "nosniff"
    return response
