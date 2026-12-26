"""A few products of the owner's own shop, live at once, so that a new site shows them
(`shop_own_samples`). They are read, checked and saved as a scrape's (scrape/run.py), with these
differences:

- only the owner's own shop, on their statement (`own_shop`);
- in the chat's turn and not in a job, within SECONDS in all;
- the first products only: one small page of a feed, or a few product pages. Those that have a
  photo and are in stock come first;
- a product goes live with its photos on, in one transaction, or isn't there at all, also when the
  worker dies on the way: the photos wait in the staging pool meanwhile, which is emptied by
  itself. Whoever starts this may publish;
- nothing goes live at a price whose currency isn't this shop's, or isn't stated;
- PRODUCTS of one shop in all, also over several calls: the rest is the scrape's, which skips these.

The website's scrape lock is held meanwhile, so a scrape and this never save one product twice."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field

from django.db import transaction
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.modules import require_enabled, values
from takeone_core.media.models import Media
from takeone_core.media.staging import delete_staged
from takeone_core.money import format_amount
from takeone_core.tenancy.context import current_tenant

from .. import catalog, purge
from ..capabilities import EDIT, IMPORT, PUBLISH
from ..columns import normalise
from ..errors import InputRefused, Refused
from ..models import Product
from . import grouping, run
from . import scrape as scraping
from .grouping import ProductGroup, Row
from .pacing import Paced
from .photo_links import PhotoLinks

PRODUCTS = 6
PHOTOS = 3  # of one product
SECONDS = 60  # one call in all; a photo or a save under way still ends
READING_SECONDS = 25  # of them for finding the products
FEED_PRODUCTS = 20  # read of a feed, to choose from
PRODUCT_PAGES = 8  # read where there is no feed

NOT_OWN = (
    "Samples come only from a shop the owner said is their own. Never show another shop's products."
)
ENOUGH = (
    f"{PRODUCTS} products of that shop are here already, which is as many as samples take. "
    "shop_scrape brings the rest, when the owner wants them."
)
NOTHING_NEW = "No product of that shop could be brought over that isn't here already."
CANT_SAVE = "it has no price or name this shop can take"
NO_TIME = "there was no time left"
PHOTOS_MISSING = "Some photos couldn't be brought over: {names}."
ONE_PRICE = (
    "That shop's public data has one price and stock for all variants of a product, so every "
    "variant got them: {names}. The owner should check them."
)
OTHER_CURRENCY = (
    "That shop's prices are in {theirs} and this one's are in {ours}, so nothing was put live. The "
    "owner can choose another currency in the shop's settings while it has no products; then "
    "ask again."
)
NO_CURRENCY = (
    "That shop's pages don't say which currency its prices are in, so nothing was put live. "
    "shop_scrape can bring its products as drafts, whose prices the owner checks first."
)


@dataclass
class Samples:
    live: list[dict] = field(default_factory=list)  # id, name, price, photos
    there: list[str] = field(default_factory=list)
    missed: dict[str, str] = field(default_factory=dict)  # a product's name -> why
    notes: list[str] = field(default_factory=list)


def bring(
    actor: Actor,
    *,
    url: str,
    own_shop: bool,
    guarded: Callable[[], AbstractContextManager[None]],
    clock=time.monotonic,
) -> Samples:
    """The samples of the shop at `url`, live (the module docstring). Every change runs in
    `guarded()`. Raises Refused, or InputRefused when nothing came."""
    require_enabled(run.SHOP)
    for capability in (IMPORT, EDIT, PUBLISH):
        require(actor, capability)
    if own_shop is not True:
        raise Refused("invalid", NOT_OWN)
    _, base = run.shop_address(url)
    room = PRODUCTS - Product.objects.filter(source="scrape", source_url=base).count()
    if room <= 0:
        raise Refused("invalid", ENOUGH)
    key = run.LOCK.format(schema=current_tenant().schema_name)
    if not run.try_lock(key):
        raise Refused("scrape_busy", run.SCRAPE_RUNNING)
    try:
        with purge.held():
            return _bring(actor, base, room, guarded, clock)
    finally:
        run.unlock(key)


def _bring(actor: Actor, base: str, room: int, guarded, clock) -> Samples:
    ends = clock() + SECONDS
    rows = _read(base, clock)
    currency = values(run.SHOP)["currency"]
    if others := sorted(c for c in rows.currencies if c != currency):  # a wrong price, live
        raise Refused("invalid", OTHER_CURRENCY.format(theirs=", ".join(others), ours=currency))
    if rows.no_currency or not rows.currencies:
        raise Refused("invalid", NO_CURRENCY)
    groups = grouping.group([Row(n, *normalise(r, currency)) for n, r in enumerate(rows, 1)])
    names = grouping.name_index()
    photos = run.Photos(
        PhotoLinks(
            lambda: scraping.photo_fetcher(run.fetcher()), robots=True, seconds=ends - clock()
        )
    )
    found = Samples()
    without: list[str] = []
    several: set[str] = set()  # of the live ones, those with more than one variant
    for g in sorted(groups, key=_shows_less):  # a stable sort: else the shop's own order
        name = run.label(g)
        if run.known(g, names):
            found.there.append(name)
        elif len(found.live) >= room:
            continue
        elif clock() >= ends:
            found.missed[name] = NO_TIME
        elif (product := _live(actor, g, base, photos, guarded)) is None:
            found.missed[name] = CANT_SAVE
        else:
            shown = product.photos.count()
            prices = [v.price_minor for v in product.variants.all()]
            if len(prices) > 1:
                several.add(product.name)
            found.live.append(
                {
                    "id": product.pk,
                    "name": product.name,
                    "price": format_amount(min(prices), currency),
                    "photos": shown,
                }
            )
            names.setdefault(grouping.norm_name(product.name), product.pk)
            if shown < min(PHOTOS, len(run.links_of(g))):
                without.append(product.name)
    if not found.live:
        raise InputRefused(NOTHING_NEW)
    if one_price := [name for name in rows.approximated if name in several]:
        found.notes.append(ONE_PRICE.format(names=scraping.named(one_price)))
    if without:
        found.notes.append(PHOTOS_MISSING.format(names=scraping.named(without)))
    return found


def _read(base: str, clock):
    """The shop's first products, as the scrape's rows."""
    fetcher = run.fetcher()
    fetcher.respect_robots = True
    paced = Paced(
        fetcher,
        delay=scraping.SCRAPE_DELAY_S,
        clock=clock,
        sleep=time.sleep,
        deadline=clock() + READING_SECONDS,
        page_bytes=scraping.SCRAPE_PAGE_MAX_BYTES,
        total_bytes=scraping.SCRAPE_MAX_BYTES,
    )
    rows = scraping.read(base, paced, first=FEED_PRODUCTS, pages=PRODUCT_PAGES)
    if not rows:
        raise InputRefused(
            scraping.ROBOTS_REFUSED if paced.robots_refused else scraping.NOTHING_FOUND
        )
    return rows


def _shows_less(g: ProductGroup) -> tuple[bool, bool]:
    """Sorts products with a photo and in stock first, then those with a photo."""
    sold_out = all(row.data.get("track_stock") and not row.data.get("stock") for row in g.rows)
    no_photo = not run.links_of(g)
    return sold_out or no_photo, no_photo


def _live(actor: Actor, g: ProductGroup, base: str, photos, guarded) -> Product | None:
    """The product with its photos, live; None when it can't be saved."""
    keys = photos.stage(g, PHOTOS)
    try:
        with guarded(), transaction.atomic():
            # Without the photos when they are what is refused: no room for them, say.
            product = run.create(actor, g, base, keys) or (keys and run.create(actor, g, base))
            if not product:
                return None
            catalog.publish(actor, [product.pk], strict=True)
            return product
    finally:  # those no product took
        delete_staged(Media.objects.filter(key__in=keys))
