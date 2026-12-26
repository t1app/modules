"""The sitemap plus each product page's schema.org `Product` data, read without the AI
(spec "Scraping another shop", 2).

- **Sitemaps:** robots.txt's `Sitemap:` lines and `/sitemap.xml`, parsed with defusedxml
  (no DTDs, entities or external references); a sitemap index is followed one level,
  product sitemaps first, at most SITEMAPS_MAX files. Only the shop's own pages count.
- **Product pages:** addresses that look like a product's (`/products/…`, `/product/…`,
  `/item/…`, `/p/…`, `/shop/…`), read in the sitemap's order. Each page's
  `<script type="application/ld+json">` blocks are parsed with `html.parser` and
  `json`; the first `Product` (also inside an `@graph`) gives the rows: an offer per
  variant when it has several named offers.

Returns None when the shop has no sitemap with product pages, or when the first
SAMPLE_PAGES product pages carry no schema.org product."""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring
from takeone_core.fetch import FetchError
from takeone_core.html import BoundedParser

from ..columns import CATEGORY_NAME_MAX, SKU_MAX
from ..limits import MAX_VARIANTS, NAME_MAX, SCRAPE_MAX_PRODUCTS
from .feeds import (
    AVAILABLE,
    ITEMS_MAX,
    SOLD_OUT,
    Rows,
    amount,
    as_dict,
    clean,
    description,
    dicts,
    links,
    options,
    scalar,
    text,
)
from .pacing import Stop, check

SITEMAPS_MAX = 10  # sitemap files read per scrape
URLS_MAX = 50_000  # page addresses kept from them
SAMPLE_PAGES = 5  # product pages without schema.org data before giving up
JSON_LD_MAX = 1024 * 1024  # characters of one JSON-LD block
PRODUCT_PATH = re.compile(r"/(?:products?|items?|p|shop|store)/[^/?#]+", re.IGNORECASE)
_SOLD_OUT = ("outofstock", "soldout", "discontinued")


def _same_shop(url: str, base: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return host == (urlsplit(base).hostname or "").lower().removeprefix("www.")


def _fetch_text(fetcher, url: str) -> str | None:
    """The page at `url` as text, or None (not fetched, not a success)."""
    try:
        result = fetcher.fetch(url)
    except FetchError:
        return None
    if not 200 <= result.status < 300:
        return None
    kind = result.headers.get("content-type", "")
    charset = re.search(r"charset=([\w-]+)", kind, re.IGNORECASE)
    try:
        return result.content.decode(charset.group(1) if charset else "utf-8", "replace")
    except LookupError:
        return result.content.decode("utf-8", "replace")


def _robots_sitemaps(base: str, fetcher) -> list[str]:
    content = _fetch_text(fetcher, f"{base}/robots.txt") or ""
    found = []
    for line in content.splitlines():
        name, _, value = line.partition(":")
        if name.strip().lower() == "sitemap" and value.strip():
            found.append(urljoin(base + "/", value.strip()))
    return found


def _locations(content: str) -> tuple[bool, list[str]]:
    """(is it a sitemap index, the `<loc>` addresses) of a sitemap file."""
    try:
        root = fromstring(content.encode("utf-8"))
    except (DefusedXmlException, SyntaxError, ValueError):
        return False, []
    is_index = root.tag.rsplit("}", 1)[-1] == "sitemapindex"
    found = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "loc" and element.text and element.text.strip():
            found.append(element.text.strip())
            if len(found) >= URLS_MAX:
                break
    return is_index, found


def sitemap_urls(base: str, fetcher, products: int | None = None) -> list[str]:
    """The shop's page addresses from its sitemaps (robots.txt's `Sitemap:` lines, then
    `/sitemap.xml`), in their order, without repeats. With `products`, no further sitemap is
    read once so many look like a product's."""
    queue = [*_robots_sitemaps_safe(base, fetcher), f"{base}/sitemap.xml"]
    seen, pages, kept = set(), [], set()
    read = 0
    try:
        while queue and read < SITEMAPS_MAX and len(pages) < URLS_MAX:
            sitemap = queue.pop(0)
            if sitemap in seen or not _same_shop(sitemap, base):
                continue
            seen.add(sitemap)
            content = _fetch_text(fetcher, sitemap)
            read += 1
            if content is None:
                continue
            is_index, found = _locations(content)
            if is_index:  # product sitemaps first
                found = found[: SITEMAPS_MAX * 10]
                found.sort(key=lambda u: "product" not in u.lower())
                queue = [u for u in found if u not in seen] + queue
                continue
            for n, url in enumerate(found):
                if n % 1000 == 0:
                    check(fetcher)
                if url not in kept and _same_shop(url, base):
                    kept.add(url)
                    pages.append(url)
                    if len(pages) >= URLS_MAX:
                        break
            if products is not None and len(product_like(pages)) >= products:
                break
    except Stop:
        pass
    return pages[:URLS_MAX]


def _robots_sitemaps_safe(base: str, fetcher) -> list[str]:
    try:
        return _robots_sitemaps(base, fetcher)
    except Stop:
        return []


def product_like(urls: list[str]) -> list[str]:
    return [u for u in urls if PRODUCT_PATH.search(urlsplit(u).path)]


def product_urls(base: str, fetcher) -> list[str]:
    """The shop's product page addresses from its sitemaps."""
    return product_like(sitemap_urls(base, fetcher))


# --- JSON-LD --------------------------------------------------------------------------


class _JsonLd(BoundedParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.blocks: list[str] = []
        self._inside = False
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.count(len(attrs))
        kind = dict(attrs).get("type") or ""
        if tag == "script" and kind.strip().lower() == "application/ld+json":
            self._inside, self._parts = True, []

    def handle_endtag(self, tag):
        self.count()
        if tag == "script" and self._inside:
            self.blocks.append("".join(self._parts))
            self._inside = False

    def handle_data(self, data):
        self.count()
        if self._inside:
            self._parts.append(data)


def _is_product(node: dict) -> bool:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return any(k in ("Product", "ProductGroup") for k in kinds if isinstance(k, str))


def _walk(node, found: list[dict], depth: int = 0) -> None:
    if depth > 6:
        return
    if isinstance(node, list):
        for item in node:
            _walk(item, found, depth + 1)
    elif isinstance(node, dict):
        if _is_product(node):
            found.append(node)
        elif "@graph" in node:
            _walk(node["@graph"], found, depth + 1)


def json_ld_products(html: str) -> list[dict]:
    """The schema.org Product (and ProductGroup) nodes in the page's JSON-LD blocks;
    blocks that aren't JSON are skipped."""
    parser = _JsonLd()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - whatever the markup, keep what was read
        pass
    if parser._inside:  # a block left open at the end of the page
        parser.blocks.append("".join(parser._parts))
    found: list[dict] = []
    for block in parser.blocks:
        if len(block) > JSON_LD_MAX:
            continue
        try:
            _walk(json.loads(block), found)
        except (ValueError, RecursionError):
            continue
    return found


def _one_or_many(value) -> list:
    """schema.org gives one value or a list of them."""
    return value[:ITEMS_MAX] if isinstance(value, list) else [value]


def _images(value, page_url: str) -> str:
    urls = []
    for item in _one_or_many(value):
        if isinstance(item, dict):
            item = scalar(item.get("url")) or scalar(item.get("contentUrl"))
        urls.append(item)
    return links(urls, page_url)


def _offers(value, depth: int = 0) -> list[dict]:
    offers = []
    for item in _one_or_many(value):
        if not isinstance(item, dict):
            continue
        if "offers" in item and item.get("@type") == "AggregateOffer" and depth < 2:
            offers.extend(_offers(item["offers"], depth + 1))
        else:
            offers.append(item)
    return offers


def _price(offer: dict) -> str:
    price = scalar(offer.get("price"))
    if not price:
        price = scalar(offer.get("lowPrice"))
    if not price:
        price = scalar(as_dict(offer.get("priceSpecification")).get("price"))
    return amount(price)


def _stock(offer: dict) -> dict[str, str]:
    availability = (scalar(offer.get("availability")) or "").rsplit("/", 1)[-1].lower()
    return SOLD_OUT if availability in _SOLD_OUT else AVAILABLE


def _category(value) -> str:
    if isinstance(value, list):
        value = next((v for v in value[:ITEMS_MAX] if isinstance(v, str)), "")
    parts = [p.strip() for p in text(value, 1000).split(">") if p.strip()]
    return " > ".join(p[:CATEGORY_NAME_MAX] for p in parts[-2:])


def product_rows(node: dict, page_url: str, found: Rows) -> list[dict[str, str]]:
    """One schema.org Product (or a ProductGroup with its variants) as rows."""
    name = text(node.get("name"), NAME_MAX)
    slug = urlsplit(page_url).path.rstrip("/").rsplit("/", 1)[-1]
    first = {
        "product_slug": text(slug, 200),
        "name": name,
        "description": description(node.get("description")),
        "categories": _category(node.get("category")),
        "photos": _images(node.get("image"), page_url),
    }
    variants = dicts(node.get("hasVariant"))
    if variants:  # a ProductGroup: one row per variant Product
        varies = _one_or_many(node.get("variesBy"))
        names = [v.rsplit("/", 1)[-1] for v in varies if isinstance(v, str) and v][:3]
        rows = []
        for i, variant in enumerate(variants[:MAX_VARIANTS]):
            offer = (_offers(variant.get("offers")) or [{}])[0]
            row = {**(first if i == 0 else {"product_slug": first["product_slug"]}), "name": name}
            row.update(_offer_cells(offer, found, variant.get("sku")))
            if names:
                options(row, [n.capitalize() for n in names], [variant.get(n) for n in names])
            else:
                options(row, ["Option"], [variant.get("name")])
            rows.append(clean(row))
        return rows
    offers = _offers(node.get("offers"))
    named = [o for o in offers if text(o.get("name"), 100)]
    if len(offers) > 1 and len(named) == len(offers):  # an offer per variant
        rows = []
        for i, offer in enumerate(offers[:MAX_VARIANTS]):
            row = {**(first if i == 0 else {"product_slug": first["product_slug"]}), "name": name}
            row.update(_offer_cells(offer, found, None))
            options(row, ["Option"], [offer.get("name")])
            rows.append(clean(row))
        return rows
    offer = offers[0] if offers else {}
    return [clean({**first, **_offer_cells(offer, found, node.get("sku"))})]


def _offer_cells(offer: dict, found: Rows, sku) -> dict[str, str]:
    if _price(offer):
        found.in_currency(offer.get("priceCurrency"))
    return {
        "sku": text(offer.get("sku") or sku, SKU_MAX),
        "price": _price(offer),
        **_stock(offer),
    }


def schema_org_products(
    base: str, fetcher, *, urls: list[str] | None = None, most: int = SCRAPE_MAX_PRODUCTS
) -> Rows | None:
    """Rows from the product pages' schema.org data (`urls`: the product pages, when
    already read from the sitemaps), of at most `most` products."""
    urls = product_urls(base, fetcher) if urls is None else urls
    found, misses = Rows(most), 0
    try:
        for url in urls:
            if found.full:
                break
            html = _fetch_text(fetcher, url)
            products = json_ld_products(html) if html else []
            if not products:
                misses += 1
                if not found and misses >= SAMPLE_PAGES:
                    return None
                continue
            check(fetcher)
            found.add_product(
                lambda node, url=url: product_rows(node, url, found),
                products[0],
                found.products + 1,
            )
    except Stop:
        pass
    return found or None
