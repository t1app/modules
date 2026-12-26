"""The shop's pages on the website's own host, filled at serve time
(takeone_core.themes.fillers): a product page (`shop.product`, at
`/<products_prefix>/:slug/`) and a category page (`shop.category`, at
`/<index_prefix>/:slug/`). Each gives the page's title and description, the picture for a
link to it, schema.org data (products) and the page's public data (the shapes of
`/_tk/api/shop/…`), so the page shows at once. A product that is missing or not live,
a category not shown, or the shop being off is the site's 404.

Moving a prefix moves the shop's pages in a new version (the platform's module pages
reconcile, sites.module_pages); the old addresses answer 404 (no redirects until a
Redirects module exists)."""

import logging
import re
from datetime import datetime

from takeone_core.contracts.modules import is_enabled, values
from takeone_core.money import format_amount
from takeone_core.themes.fillers import Fill, json_script, origin
from takeone_core.themes.models import SiteTheme
from takeone_core.themes.project import param_pages

from .catalog import SLUG_PATTERN
from .models import Product
from .public import (
    PER_PAGE,
    buying,
    category_public,
    product_public,
    search,
    shown_categories,
    visible,
)

logger = logging.getLogger(__name__)

DESCRIPTION_MAX = 160
AVAILABILITY = {
    "in_stock": "https://schema.org/InStock",
    "low": "https://schema.org/LimitedAvailability",
    "sold_out": "https://schema.org/OutOfStock",
}


def _cut(text: str, limit: int = DESCRIPTION_MAX) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _tags() -> list[str]:
    site = SiteTheme.objects.first()
    return [f"shop-{site.pk}"] if site else []


def _slug_ok(slug: str) -> bool:
    return len(slug) <= 80 and re.fullmatch(SLUG_PATTERN, slug) is not None


def _shown(product: Product, shop: dict) -> dict:
    """The product as the page's data has it, its photos on the host the page is filled for."""
    return product_public(
        product, line=shop["low_stock_line"], currency=shop["currency"], origin=origin()
    )


def _picture(products: list[Product]) -> dict:
    """The first photo of `products`, for a link to their page (Fill)."""
    for product in products:
        for photo in product.photos.all():
            return {"picture": photo.media, "picture_alt": photo.alt or product.name}
    return {}


def product_fill(slug: str) -> Fill | None:
    if not _slug_ok(slug) or not is_enabled("shop"):
        return None
    product = visible(preview=False).filter(slug=slug).first()
    if product is None:
        return None
    shop = values("shop")
    data = _shown(product, shop)
    description = product.seo_description or _cut(product.description)
    offers = [
        {
            "@type": "Offer",
            "price": format_amount(v["price_minor"], shop["currency"]),
            "priceCurrency": shop["currency"],
            "availability": AVAILABILITY[v["availability"]["state"]],
        }
        for v in data["variants"]
    ]
    ld = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": product.name,
        "description": description,
        "offers": offers,
    }
    if data["photos"]:
        ld["image"] = data["photos"][0]["url"]
    return Fill(
        title=product.name,
        seo_title=product.seo_title,
        description=description,
        kind="product",
        **_picture([product]),
        head=[json_script(ld, type_="application/ld+json")],
        data={"product": {**data, **buying()}},
        cache_tags=_tags(),
    )


def category_fill(slug: str) -> Fill | None:
    if not _slug_ok(slug) or not is_enabled("shop"):
        return None
    category = shown_categories(preview=False).filter(slug=slug).first()
    if category is None:
        return None
    shop = values("shop")
    found = search(visible(preview=False), category=category.slug)
    products = list(found[:PER_PAGE])
    items = [_shown(p, shop) for p in products]
    description = _cut(f"{category.name}: " + ", ".join(p["name"] for p in items))
    return Fill(
        title=category.name,
        description=description,
        **_picture(products),
        data={
            "category": category_public(category),
            "products": {
                "items": items,
                "total": found.count(),
                "page": 1,
                "per_page": PER_PAGE,
                **buying(),
            },
        },
        cache_tags=_tags(),
    )


def sitemap_urls(limit: int) -> list[tuple[str, datetime | None]]:
    """The shop's addresses for /sitemap.xml (at most `limit`): its live products and the
    categories shown publicly, at the addresses of the published version's published
    product and category pages (never a draft page's, nor a prefix not yet
    deployed); nothing while the shop is off."""
    if not is_enabled("shop"):
        return []
    site = SiteTheme.objects.first()
    version = site.published_version if site else None
    try:
        pages = param_pages(version.files) if version else []
    except ValueError:
        return []
    patterns = {page.module: page.path for page in pages if page.status == "published"}
    urls: list[tuple[str, datetime | None]] = []
    if product := patterns.get("shop.product"):
        live = Product.objects.filter(status=Product.Status.LIVE).order_by("slug")
        for slug, updated in live.values_list("slug", "updated_at")[:limit]:
            urls.append((product.replace(":slug", slug), updated))
    if (category := patterns.get("shop.category")) and len(urls) < limit:
        shown = shown_categories(preview=False).order_by("slug").values_list("slug", flat=True)
        for slug in shown[: limit - len(urls)]:
            urls.append((category.replace(":slug", slug), None))
    return urls


def connect() -> None:
    from takeone_core.themes import fillers

    fillers.register("shop.product", product_fill)
    fillers.register("shop.category", category_fill)
    fillers.register_sitemap(sitemap_urls, tags=("shop-{id}",))
