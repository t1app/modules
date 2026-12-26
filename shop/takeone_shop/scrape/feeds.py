"""Shop platforms' own public product feeds, read without the AI (spec "Scraping another
shop", 1): Shopify's `/products.json` and WooCommerce's Store API. They give names,
prices, variants, stock status and photo addresses as data.

Each source returns rows in the template's columns (plan D14), one per variant, or None
when the shop doesn't have that feed. Feeds give no stock counts (plan D12): a sold-out
variant becomes tracked with stock 0, an available one untracked. Every value is a
text; the scrape's checks (`columns.normalise`) read them like any file's.
A source stops at SCRAPE_MAX_PRODUCTS products (`Rows.capped`), or, asked for the `first` so
many, reads one page of that many; and, when the scrape's
budget is spent (`pacing.Stop`, also checked between products), keeps what it has.

The feeds are someone else's data, so every field is read through the typed accessors
(`as_list`, `as_dict`, `dicts`, `scalar`): a list only when it is a list, a text or
number only when it is one. A price that isn't a reasonable number stays as its text,
so the row gets a price problem. A product that still can't be read becomes one row
with a problem (`unreadable`); it never fails the scrape. Lists are cut to ITEMS_MAX
entries and de-duplicated with sets, so one huge page costs linear time."""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from urllib.parse import urljoin

from takeone_core.fetch import FetchError

from ..columns import (
    CATEGORY_NAME_MAX,
    LIST_SEPARATOR,
    OPTION_NAME_MAX,
    OPTION_VALUE_MAX,
    SKU_MAX,
    TAG_MAX,
    TAGS_MAX,
)
from ..limits import (
    DESCRIPTION_MAX,
    MAX_OPTIONS,
    MAX_PHOTOS,
    MAX_VARIANTS,
    NAME_MAX,
    SCRAPE_MAX_PRODUCTS,
)
from .pacing import Stop, check
from .text import description_text, page_text

logger = logging.getLogger(__name__)

FEED_PAGES_MAX = 50  # pages of one feed, whatever it answers
PAGE_ITEMS_MAX = 250  # products read from one feed page
ITEMS_MAX = 1000  # entries read from one list in a product (images, tags, variants...)
PRICE_DIGITS_MAX = 12  # a price's integer digits; more is no price
SHOPIFY_PAGE = "{base}/products.json?limit={size}&page={page}"
SHOPIFY_SHOP = "{base}/meta.json"
WOOCOMMERCE_PAGE = "{base}/wp-json/wc/store/v1/products?per_page={size}&page={page}"
SOLD_OUT = {"track_stock": "yes", "stock": "0"}
AVAILABLE = {"track_stock": "no"}
UNREADABLE = "Product {n}"  # the name of an unreadable product without one


class Rows(list):
    """A source's rows. `products`: how many products they make; `capped`: it stopped at
    `most` of them; `currencies`: the currencies its prices were in, and `no_currency`: some
    were in one the shop doesn't state; `approximated`: products whose variants took the
    product's price and stock."""

    def __init__(self, most: int = SCRAPE_MAX_PRODUCTS):
        super().__init__()
        self.most = most
        self.products = 0
        self.capped = False
        self.currencies: set[str] = set()
        self.no_currency = False
        self.approximated: list[str] = []

    @property
    def full(self) -> bool:
        return self.products >= self.most

    def in_currency(self, given) -> None:
        """A price is in the currency the shop calls `given`, or it doesn't say."""
        currency = text(given, 3).upper()
        if currency:
            self.currencies.add(currency)
        else:
            self.no_currency = True

    def add(self, rows: list[dict[str, str]]) -> None:
        """One product's rows (nothing once full)."""
        if self.full:
            self.capped = True
            return
        if rows:
            self.extend(rows)
            self.products += 1
            if self.full:
                self.capped = True

    def add_product(self, read, item, n: int) -> None:
        """The rows `read(item)` gives; a product it can't read is one row with a
        problem (no price), logged."""
        try:
            rows = read(item)
        except Stop:
            raise
        except Exception:  # noqa: BLE001 - one bad product never fails the scrape
            logger.warning("scrape: product %s couldn't be read", n, exc_info=True)
            rows = [unreadable(item, n)]
        self.add(rows)


# --- Typed accessors -------------------------------------------------------------------


def as_list(value) -> list:
    """`value` when it is a list (at most ITEMS_MAX entries), else []."""
    return value[:ITEMS_MAX] if isinstance(value, list) else []


def as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def dicts(value) -> list[dict]:
    """The dicts in `value` when it is a list."""
    return [item for item in as_list(value) if isinstance(item, dict)]


def scalar(value) -> str | None:
    """`value` as a text when it is a text or a number (not a bool), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, int | float | Decimal):
        return str(value)
    return None


def unreadable(item, n: int) -> dict[str, str]:
    """The row an unreadable product becomes: its name if it has one, no price."""
    name = text(as_dict(item).get("title") or as_dict(item).get("name"), NAME_MAX)
    return {"name": name or UNREADABLE.format(n=n)}


# --- Values ---------------------------------------------------------------------------


def text(value, most: int) -> str:
    """A plain one-line text of at most `most` characters ("" for anything else); any
    markup or character references in it are read as HTML."""
    value = scalar(value)
    if value is None:
        return ""
    if "<" in value or "&" in value:
        value = page_text(value[: most * 20 + 1000])
    return " ".join(value.split())[:most]


def description(value) -> str:
    value = scalar(value)
    return description_text(value)[:DESCRIPTION_MAX] if value else ""


def joined(values, most: int, count: int) -> str:
    """Texts joined with the list separator: each at most `most` characters, at most
    `count` of them, none holding the separator."""
    kept, seen = [], set()
    for value in as_list(values):
        value = text(value, most + 1).replace(LIST_SEPARATOR, " ").strip()
        if value and len(value) <= most and value not in seen:
            seen.add(value)
            kept.append(value)
            if len(kept) >= count:
                break
    return LIST_SEPARATOR.join(kept)


def links(urls, page_url: str = "", most: int = MAX_PHOTOS) -> str:
    """At most `most` photo addresses (absolute, http or https) joined with the list
    separator."""
    kept, seen = [], set()
    for url in as_list(urls):
        url = scalar(url)
        if not url or not url.strip():
            continue
        url = urljoin(page_url, url.strip()) if page_url else url.strip()
        if url.lower().startswith(("http://", "https://")) and LIST_SEPARATOR not in url:
            if url not in seen:
                seen.add(url)
                kept.append(url)
                if len(kept) >= most:
                    break
    return LIST_SEPARATOR.join(kept)


def _number(value: str) -> Decimal | None:
    """A reasonable non-negative number, or None."""
    try:
        number = Decimal(value.strip())
        if not number.is_finite() or number < 0 or number.adjusted() >= PRICE_DIGITS_MAX:
            return None
        return number
    except (ArithmeticError, ValueError):
        return None


def _as_given(value: str) -> str:
    """A price that isn't one, kept as a short text so the row gets a price problem."""
    return " ".join(value.split())[:40] or "?"


def amount(value) -> str:
    """A price as a decimal text; "" when there is none; the given text (a price
    problem for the row) when it isn't a reasonable number."""
    value = scalar(value)
    if value is None or not value.strip():
        return ""
    number = _number(value)
    return format(number, "f") if number is not None else _as_given(value)


def was_price(price: str, before: str) -> str:
    """The earlier price, when both are numbers and it is higher."""
    now = _number(price) if price else None
    then = _number(before) if before else None
    return before if now is not None and then is not None and then > now else ""


def clean(row: dict[str, str]) -> dict[str, str]:
    """The row without blank cells."""
    return {k: v for k, v in row.items() if isinstance(v, str) and v.strip()}


def options(row: dict[str, str], names: list, values: list) -> None:
    for n, (name, value) in enumerate(zip(names, values, strict=False), start=1):
        if n > MAX_OPTIONS:
            break
        row[f"option{n}_name"] = text(name, OPTION_NAME_MAX)
        row[f"option{n}_value"] = text(value, OPTION_VALUE_MAX) or "-"


def _json(fetcher, url: str):
    """The JSON at `url`, or None (not fetched, not a success, not JSON). `Stop` goes
    through."""
    try:
        result = fetcher.fetch(url)
    except FetchError:
        return None
    if not 200 <= result.status < 300:
        return None
    try:
        return json.loads(result.content)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None


# --- Shopify --------------------------------------------------------------------------


def _shopify_rows(product: dict) -> list[dict[str, str]]:
    name = text(product.get("title"), NAME_MAX)
    variants = dicts(product.get("variants"))
    names = [o.get("name") for o in dicts(product.get("options"))][:MAX_OPTIONS]
    if len(variants) == 1 and names == ["Title"]:
        names = []  # Shopify's one "Default Title" variant: no options
    tags = product.get("tags")
    if isinstance(tags, str):
        tags = tags.split(",", ITEMS_MAX)[:ITEMS_MAX]
    first = {
        "product_slug": text(product.get("handle"), 200),
        "name": name,
        "description": description(product.get("body_html")),
        "categories": text(product.get("product_type"), CATEGORY_NAME_MAX),
        "tags": joined(tags, TAG_MAX, TAGS_MAX),
        "photos": links([i.get("src") for i in dicts(product.get("images"))]),
    }
    if not variants:  # a product without a variant: one row, with no price (a problem)
        return [clean(first) or unreadable(product, 0)]
    rows = []
    for i, variant in enumerate(variants[:MAX_VARIANTS]):
        price = amount(variant.get("price"))
        row = {
            **(first if i == 0 else {"product_slug": first["product_slug"], "name": name}),
            "sku": text(variant.get("sku"), SKU_MAX),
            "price": price,
            "was_price": was_price(price, amount(variant.get("compare_at_price"))),
            **(SOLD_OUT if variant.get("available", True) is False else AVAILABLE),
        }
        options(row, names, [variant.get(f"option{n}") for n in range(1, len(names) + 1)])
        rows.append(clean(row))
    return rows


def shopify(base: str, fetcher, first: int | None = None) -> Rows | None:
    """Shopify's `/products.json`, 250 products a page, until an empty page. It has no currency:
    the shop's own is in `/meta.json` (`/cart.js` has it too, and Shopify's robots.txt says no to
    that one)."""
    found = _read_pages(
        fetcher,
        SHOPIFY_PAGE,
        250,
        first,
        base,
        lambda answer: as_dict(answer).get("products"),
        lambda product, rows: _shopify_rows(product),
    )
    if found is not None:
        try:
            shop = as_dict(_json(fetcher, SHOPIFY_SHOP.format(base=base)))
        except Stop:  # the products are read; only their currency isn't known
            shop = {}
        found.in_currency(shop.get("currency"))
    return found


# --- WooCommerce ----------------------------------------------------------------------


def _minor(value, unit: int) -> str:
    """WooCommerce's prices are minor units as text ("2400" with unit 2 is 24.00)."""
    value = scalar(value)
    if value is None or not value.strip():
        return ""
    number = _number(value)
    if number is None:
        return _as_given(value)
    return f"{number / (Decimal(10) ** unit):.{unit}f}"


def _names(items) -> list:
    return [i.get("name") for i in dicts(items)]


def _woocommerce_rows(product: dict, found: Rows) -> list[dict[str, str]]:
    prices = as_dict(product.get("prices"))
    unit = prices.get("currency_minor_unit", 2)
    unit = unit if isinstance(unit, int) and not isinstance(unit, bool) and 0 <= unit <= 4 else 2
    found.in_currency(prices.get("currency_code"))
    price = _minor(prices.get("price"), unit)
    stock = SOLD_OUT if product.get("is_in_stock", True) is False else AVAILABLE
    name = text(product.get("name"), NAME_MAX)
    first = {
        "product_slug": text(product.get("slug"), 200),
        "name": name,
        "description": description(product.get("description") or product.get("short_description")),
        "categories": joined(_names(product.get("categories")), CATEGORY_NAME_MAX, 20),
        "tags": joined(_names(product.get("tags")), TAG_MAX, TAGS_MAX),
        "photos": links([i.get("src") for i in dicts(product.get("images"))]),
        "price": price,
        "was_price": was_price(price, _minor(prices.get("regular_price"), unit)),
        **stock,
    }
    attributes = [a for a in dicts(product.get("attributes")) if a.get("has_variations") is True]
    attributes = attributes[:MAX_OPTIONS]
    variations = dicts(product.get("variations"))
    if not (attributes and variations):
        return [clean({**first, "sku": text(product.get("sku"), SKU_MAX)})]
    names = [a.get("name") for a in attributes]
    rows = []
    for i, variation in enumerate(variations[:MAX_VARIANTS]):
        given = {}
        for a in dicts(variation.get("attributes")):
            key, value = scalar(a.get("name")), scalar(a.get("value"))
            if key is not None:
                given[key.casefold()] = value
        values = []
        for attribute in attributes:
            value = given.get((scalar(attribute.get("name")) or "").casefold())
            terms = {}
            for term in dicts(attribute.get("terms")):
                slug = scalar(term.get("slug"))
                if slug is not None:
                    terms[slug] = term.get("name")
            values.append(terms.get(value, value) if value is not None else "Any")
        row = (
            dict(first)
            if i == 0
            else {"product_slug": first["product_slug"], "name": name, "price": price, **stock}
        )
        options(row, names, values)
        rows.append(clean(row))
    # The Store API's list gives no variation's own price or stock (plan D12).
    found.approximated.append(name or first["product_slug"] or "?")
    return rows


def woocommerce(base: str, fetcher, first: int | None = None) -> Rows | None:
    """WooCommerce's public Store API, 100 products a page, until an empty page."""
    return _read_pages(
        fetcher, WOOCOMMERCE_PAGE, 100, first, base, lambda answer: answer, _woocommerce_rows
    )


# --- Paging ---------------------------------------------------------------------------


def _read_pages(
    fetcher, pattern: str, size: int, first: int | None, base: str, items_of, rows_of
) -> Rows | None:
    """Read a paged feed, `size` products a page, until an empty page, a page that isn't
    this feed's, the product cap or the scrape's budget (checked between products too); only
    its `first` products when given, in one page. None when the first page isn't the feed or
    nothing was found."""
    found = Rows(first or SCRAPE_MAX_PRODUCTS)
    size = min(size, first or size)
    n = 0
    try:
        for page in range(1, (1 if first else FEED_PAGES_MAX) + 1):
            items = items_of(_json(fetcher, pattern.format(base=base, size=size, page=page)))
            if not isinstance(items, list) or not items:
                break
            for item in items[:PAGE_ITEMS_MAX]:
                check(fetcher)
                if item is None:
                    continue
                n += 1
                if isinstance(item, dict):
                    found.add_product(lambda p: rows_of(p, found), item, n)
                else:
                    found.add([unreadable(item, n)])
                if found.full:
                    break
            if found.full:
                break
    except Stop:
        pass
    return found or None
