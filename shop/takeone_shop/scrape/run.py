"""A scrape of another shop, on its own (no import batch).

`start` checks the request and defers the `scrape_shop` job (queue `imports`, never in
the request). Per website, at most one scrape waits (procrastinate's `queueing_lock`;
another start is refused with SCRAPE_WAITING) and one runs (a session advisory lock
taken by the job, which Postgres drops with the connection, so a worker that dies never
leaves it held). The job resolves its starter again (`actor_again`: a revoked key ends it)
and `run`s, within JOB_SECONDS in all (under the worker's 600 s stop grace; what is left
unsaved when time runs out is named):

- the shop is read (scrape/scrape.py: feeds, then schema.org pages; no AI);
- the policy: the owner's own shop (`own_shop`, the owner's statement) comes over word
  for word, its photos fetched by link through the safe fetcher (paced, robots.txt
  asked) into the media pipeline (`photos.add_photo`); another shop's photos are never
  fetched, and its texts are copied as the pages state them, with a warning that they
  are its words, for the builder to rewrite before they go live;
- the rows are grouped into products (scrape/grouping.py);
- **a product the shop already has (its SKU, slug or name) is skipped and named, never
  changed**;
- the rest are saved as new drafts (`Source.SCRAPE`, `source_url`), each in its own
  transaction: one refused product is named and the others are saved.

How it went reaches the chat that started it (`origin_id`) as a
`takeone_core.contracts.tools.module_event`."""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Collection
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from django.core.files.base import File
from django.db import IntegrityError, connection, transaction
from procrastinate.exceptions import AlreadyEnqueued
from pydantic import ValidationError
from takeone_core.capabilities import (
    Actor,
    CapabilityDenied,
    StarterGone,
    actor_again,
    require,
    starter_of,
)
from takeone_core.contracts.modules import ModuleOff, require_enabled, values
from takeone_core.contracts.tools import module_event
from takeone_core.fetch import Blocked, Fetcher, parse_target
from takeone_core.media.images import MediaRejected, prepare
from takeone_core.media.limits import STAGING, UploadLimited
from takeone_core.tenancy.context import current_tenant

from .. import catalog, photos, purge
from ..capabilities import EDIT, IMPORT, STOCK
from ..catalog import ProductIn
from ..columns import NO_NAME, normalise
from ..errors import InputRefused, Refused
from ..limits import MAX_PHOTOS
from ..models import Product
from . import grouping
from . import scrape as scraping
from .grouping import ProductGroup, Row
from .photo_links import PhotoLinks

logger = logging.getLogger(__name__)

SHOP = "shop"
LINK_MAX = 500  # the address the owner gives
LOCK = "shop-scrape:{schema}"  # one scrape waiting, and one running, per website
JOB_SECONDS = 540  # one scrape job in all: reading, saving and photos (stop grace: 600)

NOT_A_SHOP = "That isn't a public web address of a shop we may read."
OWN_SHOP = "Say whether this is your own shop (own_shop: true or false)."
BAD_LINK = "That link is too long or isn't a web address."
KEY_REVOKED = "The API key that started this scrape was revoked."
FAILED = "Something went wrong reading that shop. Try again later."
PHOTOS_NEEDED = "Photos weren't copied from another shop. Add your own photos."
THEIR_WORDS = (
    "The texts are the other shop's own words, copied as its pages state them: rewrite "
    "them before these products go live."
)
NOT_SAVED = "These products couldn't be saved: {names}."
SCRAPE_WAITING = (
    "A copy of another shop's products is already waiting to run on this website. Try "
    "again when it's done."
)
SCRAPE_RUNNING = (
    "A copy of another shop's products is already running on this website. Try again "
    "when it's done."
)
OUT_OF_TIME = (
    "The copy ran out of time, so these products weren't saved: {names}. Copy the shop "
    "again to add them (products already saved are skipped)."
)
PHOTOS_MISSING = "Some photos couldn't be added to these products: {names}."


@dataclass
class ScrapeReport:
    new: int = 0
    skipped: list[str] = field(default_factory=list)  # products the shop already has
    warnings: list[str] = field(default_factory=list)  # sentences for the owner


def fetcher() -> Fetcher:
    """The scrape's fetcher, the safe one (tests swap it for a fixture site)."""
    return Fetcher()


# --- Starting ------------------------------------------------------------------------------


def start(actor: Actor, *, url: str, own_shop: bool, origin_id: int | None) -> str:
    """Scrape the shop at `url` (its scheme and host; the path is dropped) in the
    `scrape_shop` job; the host. `own_shop` is the owner's statement that the shop is
    their own. Nothing is fetched here."""
    require_enabled(SHOP)
    require(actor, IMPORT)
    require(actor, EDIT)  # the job saves products: refused up front, not in the job
    if not isinstance(own_shop, bool):
        raise Refused("invalid", OWN_SHOP)
    host, base = shop_address(url)
    schema = current_tenant().schema_name
    from ..jobs import scrape_shop

    try:
        scrape_shop.configure(queueing_lock=LOCK.format(schema=schema)).defer(
            schema_name=schema,
            base_url=base,
            own_shop=own_shop,
            starter=starter_of(actor),
            origin_id=origin_id,
        )
    except AlreadyEnqueued:
        raise Refused("scrape_busy", SCRAPE_WAITING) from None
    return host


def shop_address(url: str) -> tuple[str, str]:
    """The host of the shop at `url`, and its address without the path. Refused: `invalid`."""
    url = url.strip() if isinstance(url, str) else ""
    if not url or len(url) > LINK_MAX or not url.lower().startswith(("http://", "https://")):
        raise Refused("invalid", BAD_LINK)
    try:
        target = parse_target(url)
    except Blocked:
        raise Refused("invalid", NOT_A_SHOP) from None
    return target.host, target.url[: -len(target.target)]


# --- The job ---------------------------------------------------------------------------------


def in_job(base_url: str, own_shop: bool, starter: dict, origin_id: int | None) -> None:
    """The `scrape_shop` job's work: run the scrape as its starter is now, and tell the
    chat that started it how it went."""
    host = urlsplit(base_url).hostname or base_url
    key = LOCK.format(schema=current_tenant().schema_name)
    if not try_lock(key):
        text = f"Scrape of {host} didn't start: {SCRAPE_RUNNING}"
    else:
        try:
            text = _scraped(host, base_url, own_shop, starter)
        finally:
            unlock(key)
    if origin_id is None:
        return
    try:
        module_event.send(sender=None, module=SHOP, text=text, origin_id=origin_id)
    except Exception:  # a courtesy: never fails the job
        logger.exception("shop scrape event failed origin=%s", origin_id)


def try_lock(key: str) -> bool:
    """The website's scrape lock: a session advisory lock, held by this connection
    until `unlock` or until the connection dies (a killed worker never keeps it)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", [key])
        return bool(cursor.fetchone()[0])


def unlock(key: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", [key])


def _scraped(host: str, base_url: str, own_shop: bool, starter: dict) -> str:
    """Run the scrape; the sentence for the chat."""
    try:
        report = run(actor_again(starter), base_url, own_shop)
    except StarterGone:
        text = f"Scrape of {host} failed: {KEY_REVOKED}"
    except (InputRefused, ModuleOff, CapabilityDenied, Refused) as refused:
        text = f"Scrape of {host} failed: {refused.message}"
    except Exception:
        logger.exception("shop scrape of %s failed", host)
        text = f"Scrape of {host} failed: {FAILED}"
    else:
        text = summary(host, report)
    return text


def summary(host: str, report: ScrapeReport) -> str:
    """How a scrape went, for the chat."""
    text = f"Scrape of {host}: {report.new} new drafts, {len(report.skipped)} skipped"
    if report.skipped:
        text += f" (already in the shop: {scraping.named(report.skipped)})"
    return " ".join([text + ".", *report.warnings])


def run(actor: Actor, base_url: str, own_shop: bool, *, clock=time.monotonic) -> ScrapeReport:
    """Scrape the shop at `base_url` and save its new products as drafts (the module
    docstring), within JOB_SECONDS. Raises InputRefused when nothing could be read."""
    require_enabled(SHOP)
    require(actor, IMPORT)
    ends = clock() + JOB_SECONDS
    report = ScrapeReport()
    with purge.held():
        scraped = scraping.scrape(base_url, fetcher())
        report.warnings.extend(scraped.warnings)
        rows = _policy(scraped.rows, own_shop, report)
        currency = values(SHOP)["currency"]
        groups = grouping.group([Row(n, *normalise(r, currency)) for n, r in enumerate(rows, 1)])
        names = grouping.name_index()
        new: list[ProductGroup] = []
        for g in groups:
            if known(g, names):
                report.skipped.append(label(g))
            else:
                new.append(g)
        refused: list[str] = []
        photo_misses: list[str] = []
        left = max(ends - clock(), 0)
        shop_photos = Photos(
            PhotoLinks(lambda: scraping.photo_fetcher(fetcher()), robots=True, seconds=left)
        )
        for n, g in enumerate(new):
            if clock() >= ends:  # stop cleanly with what was saved
                late = [label(other) for other in new[n:]]
                report.warnings.append(OUT_OF_TIME.format(names=scraping.named(late)))
                break
            if n and known(g, names):  # the same name as a product saved just now
                report.skipped.append(label(g))
                continue
            product = create(actor, g, base_url)
            if product is None:
                refused.append(label(g))
                continue
            report.new += 1
            names.setdefault(grouping.norm_name(product.name), product.pk)  # once per scrape
            if own_shop and not shop_photos.add(actor, product.pk, g):
                photo_misses.append(product.name)
        if refused:
            report.warnings.append(NOT_SAVED.format(names=scraping.named(refused)))
        if photo_misses:
            report.warnings.append(PHOTOS_MISSING.format(names=scraping.named(photo_misses)))
    return report


TEXTS = ("description", "seo_title", "seo_description")


def _policy(rows: list[dict[str, str]], own_shop: bool, report: ScrapeReport) -> list[dict]:
    """The owner's own shop: as it is. Another shop: no photos (never fetched), its texts
    as its pages state them, with the warnings that say so."""
    if own_shop:
        return rows
    if any(row.get("photos") for row in rows):
        report.warnings.append(PHOTOS_NEEDED)
    if any(row.get(column) for row in rows for column in TEXTS):
        report.warnings.append(THEIR_WORDS)
    return [{k: v for k, v in row.items() if k != "photos"} for row in rows]


def label(g: ProductGroup) -> str:
    return str(g.first("name") or g.first("product_slug") or g.first("sku") or g.key)


def known(g: ProductGroup, names: dict[str, int]) -> bool:
    """The shop already has this product: by a variant's SKU, its slug, or its name."""
    if grouping.match(g, names) is not None:
        return True
    name = grouping.norm_name(g.first("name") or "")
    return bool(name) and name in names


def _good(g: ProductGroup) -> list[Row]:
    """The group's rows that can be saved. Variant rows may leave the name out."""
    named = any("name" in row.data for row in g.rows)
    return [
        row for row in g.rows if not [p for p in row.problems if not (named and p.code == NO_NAME)]
    ]


def _category_slugs(actor: Actor, paths: list[list[str]]) -> list[str]:
    """The categories named `paths` ("Parent > Child"), made when missing."""
    found = grouping.category_lookup()
    slugs = []
    for path in paths:
        parent = None
        for depth in range(len(path)):
            key = tuple(n.casefold() for n in path[: depth + 1])
            category = found.get(key)
            if category is None:
                category = catalog.create_category(
                    actor, path[depth], parent.pk if parent else None
                )
                found[key] = category
            parent = category
        slugs.append(parent.slug)
    return slugs


def create(
    actor: Actor, g: ProductGroup, base_url: str, photo_keys: Collection[str] = ()
) -> Product | None:
    """The group's good rows as one new draft, with the staged photos `photo_keys`; None when it
    can't be saved."""
    rows = _good(g)
    if not rows:
        return None
    first = rows[0]
    # Who may not touch stock gets the products without what the shop says of it.
    counted = set() if STOCK in actor.capabilities else {"track_stock", "stock", "low_stock_line"}
    cells = [cell for cell in grouping.VARIANT_FIELDS if cell not in counted]
    try:
        with transaction.atomic():  # categories made for it go with a refused product
            fields = {k: g.first(k) for k in grouping.PRODUCT_FIELDS if g.first(k) is not None}
            data = ProductIn(
                **fields,
                slug=g.first("product_slug"),
                categories=_category_slugs(actor, g.first("categories") or []),
                option_names=[name for name, _ in first.data.get("options", [])],
                variants=[
                    {
                        "options": [value for _, value in row.data.get("options", [])],
                        **{k: row.data[k] for k in cells if k in row.data},
                    }
                    for row in rows
                ],
                photos=list(photo_keys),
            )
            return catalog.create_product(actor, data, source="scrape", source_url=base_url)
    except (ValidationError, Refused, CapabilityDenied, IntegrityError):
        return None  # IntegrityError: a slug or SKU taken meanwhile by another save


def links_of(g: ProductGroup) -> list[str]:
    """The group's photo links, each once."""
    return list(dict.fromkeys(link for row in g.rows for link in row.data.get("photos", [])))


class Photos:
    """The own shop's photo links, fetched through the safe fetcher (one budget for the
    whole scrape) and added through the media pipeline. Once the shop's photo storage
    is full, nothing more is fetched."""

    def __init__(self, links: PhotoLinks):
        self.links = links
        self.full = False

    def stage(self, g: ProductGroup, most: int) -> list[str]:
        """The media keys of the group's first `most` photos that could be had, in the pool where
        pictures wait for the product that takes them (takeone_core.media.staging)."""
        keys = []
        for link in links_of(g)[:most]:
            if self.full or photos.used() >= photos.allowance():
                break
            try:
                name, content = self._fetched(link)
                media = prepare(File(io.BytesIO(content), name=name), pool=STAGING)
                media.save()
                keys.append(media.key)
            except (InputRefused, MediaRejected, UploadLimited):
                continue
            except Exception:  # noqa: BLE001 - the product comes without it
                logger.exception("shop scrape: a photo couldn't be staged")
        return keys

    def _fetched(self, link: str) -> tuple[str, bytes]:
        return urlsplit(link).path.rsplit("/", 1)[-1][:100] or "photo", self.links.fetch(link)

    def add(self, actor: Actor, product_id: int, g: ProductGroup) -> bool:
        """The group's photo links on the product; False when one wasn't added."""
        complete = True
        for link in links_of(g)[:MAX_PHOTOS]:
            if self.full:
                return False
            try:
                name, content = self._fetched(link)
                photos.add_photo(
                    actor, product_id, File(io.BytesIO(content), name=name), skip_same=True
                )
            except photos.AlreadyThere:
                continue
            except Refused as refused:
                self.full = self.full or refused.code == "allowance"
                complete = False
            except InputRefused:
                complete = False
            except Exception:  # noqa: BLE001 - the product stays; the photo is named missing
                logger.exception("shop scrape: a photo of product %s failed", product_id)
                complete = False
        return complete
