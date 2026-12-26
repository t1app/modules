"""One scrape of another shop, in the scrape job (spec "Scraping another shop"; plan D11).

The sources are tried cheapest first, and the first that finds products is used:
1. Shopify's `/products.json` (feeds.shopify);
2. WooCommerce's Store API (feeds.woocommerce);
3. the sitemap's product pages with schema.org data (schema_org).

No AI reads anything: the scrape copies what the pages state, and
a shop with none of these has nothing a scrape can read.

Everything is fetched through the safe fetcher (`takeone_core.fetch`) with
robots.txt respected, at most SCRAPE_MAX_PRODUCTS + 50 pages, SCRAPE_PAGE_MAX_BYTES a
page and SCRAPE_MAX_BYTES in all, waiting SCRAPE_DELAY_S between one host's requests,
within SCRAPE_SECONDS. Reaching a limit ends the scrape with what was found and a
warning.

What is done with the rows (the policy for another shop's texts and photos, the drafts)
is scrape/run.py's."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from takeone_core.contracts.modules import values
from takeone_core.fetch import Fetcher

from ..errors import InputRefused
from ..limits import SCRAPE_MAX_PRODUCTS
from . import feeds, pacing, schema_org
from .feeds import Rows
from .pacing import Paced

SCRAPE_DELAY_S = 1.0  # between two requests to one host (D11)
SCRAPE_SECONDS = 420  # reading one shop (D11), within the job's run.JOB_SECONDS
SCRAPE_PAGE_MAX_BYTES = 5 * 1024**2  # one page or feed page
SCRAPE_MAX_BYTES = 200 * 1024**2  # every page of one scrape

# Failures (the scrape ends with nothing saved).
ROBOTS_REFUSED = "This shop's robots.txt doesn't let us read it, so nothing was copied."
NOTHING_FOUND = (
    "We found no product data we can read on that address. Check that it is the shop's "
    "address, or send its products as a spreadsheet."
)

# Warnings (the scrape goes on).
NAMES_SHOWN = 10  # products named in a warning
CAPPED = (
    f"A scrape takes at most {SCRAPE_MAX_PRODUCTS} products, so it stopped there. "
    "Send the rest as a spreadsheet."
)
DEADLINE = (
    f"Reading this shop took over {SCRAPE_SECONDS // 60} minutes, so the scrape "
    "stopped with the products it had found."
)
LIMITED = "This shop's pages were more than one scrape may read, so it stopped there."
OTHER_CURRENCY = (
    "This shop's prices are in {currencies}, not in your shop's currency. They were "
    "kept as numbers: check them."
)
VARIATION_PRICES = (
    "Variation prices and stock aren't in this shop's public data, so these products' "
    "variants got the product's price and stock: {names}. Set them before going live."
)


@dataclass
class Scraped:
    """What a scrape found: rows in the template's columns, and its warnings."""

    rows: list[dict[str, str]]
    warnings: list[str] = field(default_factory=list)


def photo_fetcher(fetcher):
    """The fetcher for a scrape's photos: paced like the pages (D11)."""
    return Paced(fetcher, delay=SCRAPE_DELAY_S, clock=time.monotonic, sleep=time.sleep)


def named(names: list[str]) -> str:
    """Up to NAMES_SHOWN names, then how many more."""
    shown = ", ".join(names[:NAMES_SHOWN])
    more = len(names) - NAMES_SHOWN
    return f"{shown} and {more} more" if more > 0 else shown


def read(base: str, paced: Paced, *, first: int | None = None, pages: int | None = None):
    """The rows of the first source that finds products (`Rows`), or None. `first`: only so many
    products of a feed, and `pages`: of so many product pages."""
    rows: Rows | None = None
    for source in (feeds.shopify, feeds.woocommerce):
        if rows is None and not paced.stopped:
            rows = source(base, paced, first)
    if rows is None and not paced.stopped:
        urls = schema_org.product_like(schema_org.sitemap_urls(base, paced, pages))
        if not paced.stopped:
            most = pages or SCRAPE_MAX_PRODUCTS
            rows = schema_org.schema_org_products(base, paced, urls=urls, most=most)
    return rows


def other_currency(rows: Rows) -> str | None:
    """The warning when the shop's prices are in another currency than this website's shop."""
    others = sorted(c for c in rows.currencies if c != values("shop")["currency"])
    return OTHER_CURRENCY.format(currencies=", ".join(others)) if others else None


def scrape(base: str, fetcher=None, *, clock=time.monotonic, sleep=time.sleep) -> Scraped:
    """The products of the shop at `base` (its scheme and host), as template-column
    rows. Raises InputRefused (with the owner's message) when nothing was found."""
    fetcher = fetcher if fetcher is not None else Fetcher()
    fetcher.max_pages = SCRAPE_MAX_PRODUCTS + 50
    fetcher.respect_robots = True
    paced = Paced(
        fetcher,
        delay=SCRAPE_DELAY_S,
        clock=clock,
        sleep=sleep,
        deadline=clock() + SCRAPE_SECONDS,
        page_bytes=SCRAPE_PAGE_MAX_BYTES,
        total_bytes=SCRAPE_MAX_BYTES,
    )
    base = base.rstrip("/")
    warnings: list[str] = []
    rows = read(base, paced)
    if paced.stopped:
        warnings.append(DEADLINE if paced.stopped == pacing.DEADLINE else LIMITED)
    if not rows:
        raise InputRefused(ROBOTS_REFUSED if paced.robots_refused else NOTHING_FOUND)
    if rows.capped:
        warnings.append(CAPPED)
    if rows.approximated:
        warnings.append(VARIATION_PRICES.format(names=named(rows.approximated)))
    if (other := other_currency(rows)) is not None:
        warnings.append(other)
    return Scraped(list(rows), warnings)
