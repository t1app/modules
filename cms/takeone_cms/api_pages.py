"""The pages for the website's visitors, on its own host: `GET /_tk/api/cms/pages`, the
published version's published pages, cached at the edge for a minute (`Cache-Tag: site-<id>`,
purged on Deploy). A valid preview token (`X-TK-Preview`) lists the newest version's pages, drafts
too, never cached; a request marked as a preview whose token isn't valid sees what the public
sees, but is never edge-cached either (the edge ignores `Vary`). What the owner manages is in
content.py."""

from typing import Literal

from django.http import HttpResponse
from django.utils.cache import patch_vary_headers
from ninja import Router, Schema
from takeone_core.cache import tag_header
from takeone_core.siteapi.csrf import PREVIEW_HEADER
from takeone_core.siteapi.limits import limit
from takeone_core.themes.models import SiteTheme, SiteVersion
from takeone_core.themes.preview import opens_preview
from takeone_core.themes.project import page_words, pages_json

CACHE_CONTROL = "public, max-age=0, s-maxage=60"
PREVIEW_CACHE = "private, no-store"
PREVIEW_PARAM = "preview"

public_router = Router(tags=["cms"])


class PublicPageOut(Schema):
    path: str
    title: str
    description: str
    in_nav: bool
    status: Literal["draft", "published"] | None = None  # in previews only


def _public(page, words, *, preview: bool) -> dict:
    shown = {
        "path": page.path,
        "title": words.title,
        "description": words.description,
        "in_nav": page.in_nav,
    }
    return {**shown, "status": page.status} if preview else shown


@public_router.get("/cms/pages", response=list[PublicPageOut], exclude_unset=True)
@limit("cms_pages", per_ip=(120, 60), per_site=(6000, 60))
def public_pages(request, response: HttpResponse):
    """The published pages, in the menu's order; in a preview the newest version's, drafts too,
    each with its `status`. None before the first deploy."""
    site = SiteTheme.current()
    preview = opens_preview(request.headers.get(PREVIEW_HEADER, ""))
    patch_vary_headers(response, [PREVIEW_HEADER])
    if preview or PREVIEW_HEADER in request.headers or PREVIEW_PARAM in request.GET:
        response["Cache-Control"] = PREVIEW_CACHE
    else:
        response["Cache-Control"] = CACHE_CONTROL
        response["Cache-Tag"] = tag_header(f"site-{site.pk}")
    version = SiteVersion.latest(site) if preview else site.published_version
    if version is None:
        return []
    try:
        listed, words = pages_json(version.files).pages, page_words(version.files)
    except ValueError:
        return []
    return [
        _public(page, words[page.name], preview=preview)
        for page in listed
        if preview or page.status == "published"
    ]
