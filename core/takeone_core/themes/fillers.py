"""Serve-time fill of parameter pages (`/products/:slug/`): the build pre-renders such a
page once, as a template (`products/__tk_param__/index.html`); for each address the
page's module (pages.json `module`, like `shop.product`) gives what the page shows, and
`fill_page` writes it into the template's head:

- the title and the meta description, and what a link to the page shows (Open Graph);
- the module's own head tags (JSON-LD), built with `json_script`;
- `<meta name="tk-param" content="<slug>">` (the kit's `useParam`);
- `<script type="application/json" id="tk-page-data">` with the page's data, which the
  kit's hooks read before asking the API.

`with_address` puts the website's address into the Open Graph tags and the JSON-LD of every
page, the pre-rendered ones too: a build doesn't know it, and a website can have several.

The site's CSP is unchanged: a JSON script doesn't run. Modules register their fillers
(`register`) and their sitemap sources (`register_sitemap`) in AppConfig.ready."""

import json
import re
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime

from django.utils.html import escape

from takeone_core.media.models import Media
from takeone_core.media.serve import link_picture


@dataclass
class Fill:
    title: str  # the <title> has the website's name after it
    description: str
    head: list[str] = field(default_factory=list)  # whole tags, values escaped
    data: dict = field(default_factory=dict)
    cache_tags: list[str] = field(default_factory=list)
    seo_title: str = ""  # the whole <title>, in place of `title`
    kind: str = "website"  # og:type
    picture: Media | None = None  # og:image, with the words `picture_alt`
    picture_alt: str = ""


Filler = Callable[[str], Fill | None]  # the address's slug -> the fill, or None: 404

# (at most this many) -> (path, last modified or None)
SitemapEntries = Callable[[int], Iterable[tuple[str, datetime | None]]]


@dataclass(frozen=True)
class SitemapSource:
    """A module's addresses for /sitemap.xml: `fn(limit)` gives at most `limit` (path,
    last modified or None) for the current website; `tags` are the cache tags of that
    data (`{id}`: the site's id), so the sitemap is purged with it."""

    fn: SitemapEntries
    tags: tuple[str, ...] = ()


_fillers: dict[str, Filler] = {}
_sitemaps: list[SitemapSource] = []

# The site's origin (https://example.com) while a page is filled or a sitemap is made,
# for the absolute URLs Open Graph and sitemaps need.
_origin: ContextVar[str] = ContextVar("tk_fill_origin", default="")


def register(name: str, fn: Filler) -> None:
    """The filler of the module pages named `name` (pages.json `module`)."""
    _fillers[name] = fn


def filler(name: str | None) -> Filler | None:
    return _fillers.get(name) if name else None


def register_sitemap(fn: SitemapEntries, *, tags: Iterable[str] = ()) -> None:
    """A source of sitemap entries: (path, last modified) for the current website."""
    if all(source.fn is not fn for source in _sitemaps):
        _sitemaps.append(SitemapSource(fn, tuple(tags)))


def sitemap_sources() -> list[SitemapSource]:
    return list(_sitemaps)


def request_origin(request) -> str:
    """The site's origin as this visitor asked for it (no trailing slash): its take.one
    address or its own domain, and http where the request is (development, the AI's
    screenshot browser). The host is one of the website's (the Domain table lets no other
    in), and the edge caches each host apart, so an answer may hold it."""
    return f"{request.scheme}://{request.get_host()}"


def origin() -> str:
    """The site's origin while filling (no trailing slash), else ''."""
    return _origin.get()


class origin_set:
    """`with origin_set("https://example.com"):` around a fill or a sitemap."""

    def __init__(self, value: str):
        self.value = value

    def __enter__(self):
        self.token = _origin.set(self.value)

    def __exit__(self, *exc):
        _origin.reset(self.token)


def meta_tag(**attrs: str) -> str:
    """`<meta a="…" b="…">` with every value escaped (`property_` names `property`)."""
    parts = " ".join(
        f'{name.rstrip("_").replace("_", "-")}="{escape(value)}"' for name, value in attrs.items()
    )
    return f"<meta {parts}>"


def script_json(data) -> str:
    """JSON safe inside a <script> element: no `</`, `<!--`, U+2028 or U+2029 can end it
    or break it."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def json_script(data, *, type_: str, id_: str = "") -> str:
    ident = f' id="{escape(id_)}"' if id_ else ""
    return f'<script type="{escape(type_)}"{ident}>{script_json(data)}</script>'


def page_title(title: str, site_name: str) -> str:
    """The <title> of a page without a search title: `title` with the website's name, unless that
    is in it already (`pageTitle` in packages/base/src/head.ts)."""
    return title if site_name.lower() in title.lower() else f"{title} – {site_name}"


_TITLE = re.compile(r"<title>.*?</title>", re.IGNORECASE | re.DOTALL)
_DESCRIPTION = re.compile(r"""\s*<meta\s+name=["']description["'][^>]*>""", re.IGNORECASE)
_HEAD_END = re.compile(r"</head\s*>", re.IGNORECASE)


def _link_tags(fill: Fill, path: str) -> list[str]:
    """What a link to the page shows. The template has the website's name and language already."""
    tags = [("og:type", fill.kind), ("og:title", fill.seo_title or fill.title)]
    if fill.description:
        tags.append(("og:description", fill.description))
    tags.append(("og:url", path))
    if fill.picture is not None:
        url, width, height = link_picture(fill.picture)
        tags += [("og:image", url), ("og:image:width", width), ("og:image:height", height)]
        if fill.picture_alt:
            tags.append(("og:image:alt", fill.picture_alt))
    card = "summary" if fill.picture is None else "summary_large_image"
    return [
        *(meta_tag(property_=name, content=str(value)) for name, value in tags),
        meta_tag(name="twitter:card", content=card),
    ]


def fill_page(template: bytes, fill: Fill, param: str, *, path: str, site_name: str) -> bytes:
    """`template` (a built parameter page) with `fill` in its head and `param` (the
    address's slug) as `<meta name="tk-param">`. `path`: the page's address on the website."""
    text = template.decode("utf-8", errors="replace")
    head = f"<title>{escape(fill.seo_title or page_title(fill.title, site_name))}</title>"
    head += meta_tag(name="description", content=fill.description)
    text = _DESCRIPTION.sub("", text)
    if _TITLE.search(text):
        text = _TITLE.sub(lambda _m: head, text, count=1)
        head = ""
    extra = [
        *_link_tags(fill, path),
        *fill.head,
        meta_tag(name="tk-param", content=param),
        json_script(fill.data, type_="application/json", id_="tk-page-data"),
    ]
    block = head + "".join(extra)
    match = _HEAD_END.search(text)
    at = match.start() if match else 0
    return (text[:at] + block + text[at:]).encode("utf-8")


_LINK_PATHS = re.compile(rb'(<meta property="og:(?:url|image)" content=")(?=/)')
_LD = re.compile(rb'<script type="application/ld\+json">.*?</script>', re.DOTALL)
_LD_PATHS = re.compile(rb'("(?:url|image|logo)":")(?=/)')


def with_address(html: bytes, origin: str) -> bytes:
    """`html` with the website's address (`origin`) before the paths in og:url, og:image and what
    search engines are told of a post or of the business (JSON-LD): who reads those opens them from
    elsewhere. A text is never taken for a path: in JSON its quotes are escaped."""
    head, end, rest = html.partition(b"</head>")
    head = _LINK_PATHS.sub(lambda m: m[1] + escape(origin).encode(), head)
    address = script_json(origin)[1:-1].encode()
    head = _LD.sub(lambda ld: _LD_PATHS.sub(lambda m: m[1] + address, ld[0]), head)
    return head + end + rest
