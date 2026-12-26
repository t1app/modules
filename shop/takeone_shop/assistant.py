"""The shop's tools for the chat's AI (takeone_core.contracts.tools): thin tools over the
shop's service layer, acting as the AI for the person chatting (`turn.actor`), never
with more rights. Declared in the shop's declaration (`tools`, `guide`), so whoever hosts
the chat lists them while the shop is on (when it is switched off meanwhile, a call
answers that it is off); refusals come back as error results.

- The tools are free, and the shop runs no AI of its own. The scrape uses none.
- They never touch products the owner didn't name: saving and archiving take explicit
  ids (or new products), and publishing by a filter takes only the drafts (status
  "draft").
- The shop never reads a file (docs/modules/standard.md §1). Photos come as media keys
  (`add_photos`, a new product's `photos`): images the chat staged (`files_to_library`)
  or the shop already has. The save adopts staged ones into the shop's pool in the same
  call (photos.attach), since the turn deletes the staged images nobody adopted when it
  ends.
- A save applies its changes directly, up to SAVE_MAX products a call. Its prices are
  text in the shop's currency ("12.50"), read by takeone_core.money: the AI never writes
  minor units, which the owner's and the key API take.
- A scrape started here carries the turn's `origin_id`: the chat hears how it went when
  it finishes (a takeone_core.contracts.tools.module_event, scrape/run.py).
- What the shop stores (names, descriptions, scraped text) reaches the model only framed
  as data (takeone_core.prompt_data.framed).
- Every change runs inside `turn.guarded()`.
- What visitors see at once (publishing, archiving, stock, a live product's change, the own
  samples) is marked live (Tool.live, require_live): while the website's switch over the AI's
  live actions is off, the platform refuses it and the AI says where the owner does it.
"""

import json
from functools import cache
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from takeone_core import capabilities
from takeone_core.capabilities import Actor
from takeone_core.contracts import modules
from takeone_core.contracts.tools import (
    Answer,
    StrictIn,
    Tool,
    Turn,
    error,
    input_errors,
    ok,
    require_live,
)
from takeone_core.money import AmountError, format_amount, parse_amount
from takeone_core.prompt_data import framed
from takeone_core.rows import MAX_ID

from . import catalog, stock
from .capabilities import PUBLISH
from .catalog import ProductFilter, ProductIn, ProductPatch
from .errors import InputRefused, Refused
from .limits import MAX_PHOTOS, SAVE_MAX
from .models import Product
from .scrape import run as scrape_run
from .scrape import samples

SHOP = "shop"
# How the owner does what the AI may not while it doesn't act live (Tool.live, require_live).
OWNER_PUBLISHES = "they publish the drafts in Content, Shop, Products."
OWNER_CHANGES_LIVE = (
    "they change live products in Content, Shop, Products. Drafts change without update_live."
)
OWNER_ARCHIVES = "they archive products in Content, Shop, Products."
OWNER_SETS_STOCK = "they set the stock in Content, Shop, Products."
OWNER_BRINGS = "shop_scrape brings their products as drafts, which they publish themselves."
NEEDS_A_SELECTION = (
    "Publish by a filter only for the drafts (status draft): name the products otherwise."
)
SCRAPING = (
    "Reading the shop at {host} in the background. How it went comes in the chat when "
    "it is done; nothing more is needed now."
)
SAMPLED = (
    "Products of the owner's own shop, now live in this one (`live`), those that were there "
    "already, those that didn't come and why, and what to tell the owner (`notes`)."
)
FOUND_MAX = 50  # products one find shows
CATEGORIES_SHOWN = 200  # categories a find's answer lists
ID = Annotated[int, Field(strict=True, ge=1, le=MAX_ID)]
WORKING = "Working on the shop…"
STARTING = "Starting…"


# --- the tools' inputs ---------------------------------------------------------------------


_In = StrictIn  # no other fields, no coercion


class FindProducts(_In):
    q: str = Field(
        default="", max_length=catalog.SEARCH_MAX, description="Words in a name, address or SKU."
    )
    status: Literal["", "draft", "live", "archived"] = Field(default="", description='"": any.')
    category: str = Field(default="", max_length=80, description='A category\'s slug; "": any.')
    skus: list[Annotated[str, Field(max_length=64)]] = Field(
        default_factory=list,
        max_length=catalog.LOOKUP_MAX,
        description="Exact SKUs to look up (any status); with skus or names, q, status "
        "and category are ignored and the answer is compact.",
    )
    names: list[Annotated[str, Field(max_length=catalog.NAME_MAX)]] = Field(
        default_factory=list,
        max_length=catalog.LOOKUP_MAX,
        description="Exact product names to look up, ignoring case (any status).",
    )


Price = Annotated[
    str, Field(max_length=40, description='As text, in the shop\'s currency: "12.50".')
]


# catalog.VariantIn with its prices as text (no docstring: it would go into the schema).
class NewVariant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    options: catalog.Options = []
    sku: catalog.Sku = None
    price: Price
    was_price: Price | None = None
    track_stock: Annotated[bool, Field(strict=True)] = True
    stock: catalog.Count = 0
    low_stock_line: catalog.Count | None = None


class NewProduct(ProductIn):
    variants: Annotated[list[NewVariant], Field(min_length=1, max_length=catalog.MAX_VARIANTS)]


class VariantChange(_In):
    """A change to the variant `id`, or a new variant when `id` is null. Null fields
    stay as they are; `clear` empties the ones named."""

    id: ID | None = None
    options: list[str] | None = Field(default=None, description="New variants only.")
    sku: str | None = None
    price: Price | None = None
    was_price: Price | None = None
    track_stock: bool | None = None
    stock: int | None = None
    low_stock_line: int | None = None
    clear: list[Literal["sku", "was_price", "low_stock_line"]] = Field(default_factory=list)


class ProductChange(_In):
    """What changes; null fields stay as they are. Variants not listed stay too."""

    name: str | None = None
    slug: str | None = None
    description: str | None = None
    categories: list[str] | None = Field(default=None, description="Category slugs.")
    tags: list[str] | None = None
    seo_title: str | None = None
    seo_description: str | None = None
    option_names: list[str] | None = None
    variants: list[VariantChange] | None = None
    remove_variant_ids: list[ID] = Field(default_factory=list)
    add_photos: list[catalog.MediaKey] = Field(
        default_factory=list,
        max_length=MAX_PHOTOS,
        description="Media keys (m/…) of images to show after the product's photos.",
    )


class ProductEdit(_In):
    id: ID
    patch: ProductChange


class SaveProducts(_In):
    products: list[NewProduct | ProductEdit] = Field(
        min_length=1,
        max_length=SAVE_MAX,
        description="New products (saved as drafts; `photos`: "
        f"media keys, at most {MAX_PHOTOS}), or {{id, patch}} for products the owner named.",
    )
    update_existing: bool = Field(
        default=False,
        description="True: a new product the shop already has (a variant's SKU, else its "
        "name) changes that product instead: what it gives, its variants by SKU or options "
        "(others added); its photos stay. A live one is refused, unless update_live.",
    )
    update_live: bool = Field(
        default=False,
        description="Change live products too (by id, or found by update_existing), on the "
        "site at once; without it a live one is refused. Only when the owner asked for the "
        "change to the products, prices, stock or photos they have.",
    )


class PublishFilter(_In):
    status: Literal["draft"] | None = Field(default=None, description='"draft": the drafts.')
    q: str = Field(default="", max_length=catalog.SEARCH_MAX)
    category: str | None = None


class Publish(_In):
    ids: list[ID] | None = Field(default=None, max_length=SAVE_MAX)
    filter: PublishFilter | None = None


class Scrape(_In):
    url: str = Field(max_length=scrape_run.LINK_MAX)
    own_shop: bool = Field(description="The owner said this shop is their own.")


class OwnSamples(_In):
    url: str = Field(max_length=scrape_run.LINK_MAX)
    own_shop: bool = Field(
        description="The owner said this shop is their own. No other shop gives samples."
    )


class Stock(_In):
    variant_id: ID
    mode: Literal["set", "adjust"] = Field(
        description="set: `amount` is the new count; adjust: `amount` is added (negative: "
        "taken away)."
    )
    amount: int
    reason: Literal["manual", "correction"] = "manual"
    note: str = Field(default="", max_length=stock.NOTE_MAX)


class Archive(_In):
    ids: list[ID] = Field(min_length=1, max_length=SAVE_MAX)


# --- running ---------------------------------------------------------------------------


def _data(what: str, value) -> str:
    """`value` (the shop's data) as JSON, framed as data for the model."""
    return framed(what, [("data", json.dumps(value, ensure_ascii=False, indent=1))])


# --- finding -------------------------------------------------------------------------------


def _currency() -> str:
    return modules.values(SHOP)["currency"]


def _product(product: Product, currency: str) -> dict:
    return {
        "id": product.pk,
        "name": product.name,
        "slug": product.slug,
        "status": product.status,
        "categories": [c.slug for c in product.categories.all()],
        "option_names": list(product.option_names),
        "variants": [
            {
                "id": v.pk,
                "options": list(v.options),
                "sku": v.sku,
                "price": format_amount(v.price_minor, currency),
                "track_stock": v.track_stock,
                "stock": v.stock,
            }
            for v in product.variants.all()
        ],
    }


def _compact(product: Product) -> dict:
    """A looked-up product, short: what an import matches and patches it by."""
    return {
        "id": product.pk,
        "name": product.name,
        "status": product.status,
        "option_names": list(product.option_names),
        "variants": [
            {
                "id": v.pk,
                "sku": v.sku,
                "options": list(v.options),
                "stock": v.stock if v.track_stock else None,  # None: not counted
            }
            for v in product.variants.all()
        ],
    }


def _categories(actor: Actor) -> list[dict]:
    """The shop's categories (slug, name, the parent's slug), the first CATEGORIES_SHOWN."""
    shown = catalog.list_categories(actor)[:CATEGORIES_SHOWN]
    slugs = {c.pk: c.slug for c in shown}
    return [
        {"slug": c.slug, "name": c.name, "parent": slugs.get(c.parent_id) if c.parent_id else None}
        for c in shown
    ]


def _find(turn: Turn, data: FindProducts, actor: Actor) -> Answer:
    currency = _currency()
    if data.skus or data.names:
        found = catalog.lookup_products(actor, data.skus, data.names)
        shown = {
            "currency": currency,
            "categories": _categories(actor),
            "products": [_compact(p) for p in found],
        }
        head = f"{len(found)} product{'s' if len(found) != 1 else ''} with those SKUs or names"
        if len(found) >= catalog.LOOKUP_FOUND_MAX:
            head += f" (the first {catalog.LOOKUP_FOUND_MAX}: look up fewer at a time)"
        return ok(_data(head + ".", shown))
    f = ProductFilter(q=data.q, status=data.status or None, category=data.category or None)
    found, total = catalog.list_products(actor, f, per_page=FOUND_MAX)
    shown = {
        "total": total,
        "currency": currency,
        "categories": _categories(actor),
        "products": [_product(p, currency) for p in found],
    }
    head = f"{total} product{'s' if total != 1 else ''} found"
    if total > len(found):
        head += f" (showing {len(found)}: narrow the search for the rest)"
    return ok(_data(head + ".", shown))


# --- saving --------------------------------------------------------------------------------


PRICE_FIELDS = {"price": "price_minor", "was_price": "was_price_minor"}  # the catalogue's


def _minor(variant: dict, currency: str) -> dict:
    """A variant's given fields as the catalogue takes them: its prices read from text."""
    out = {}
    for field, value in variant.items():
        if field in PRICE_FIELDS and value is not None:
            try:
                value = parse_amount(value, currency)
            except AmountError as exc:
                raise Refused("invalid", f"{field}: {exc.message}") from None
        out[PRICE_FIELDS.get(field, field)] = value
    return out


def _product_in(item: NewProduct, currency: str) -> ProductIn:
    """The catalogue's new product, with only the fields given (as_changes needs that)."""
    given = item.model_dump(exclude_unset=True)
    given["variants"] = [_minor(v, currency) for v in given["variants"]]
    return ProductIn.model_validate(given)


def _patch(change: ProductChange, currency: str) -> ProductPatch:
    given = change.model_dump(
        exclude_none=True, exclude={"variants", "remove_variant_ids", "add_photos"}
    )
    if change.variants is not None:
        variants = []
        for v in change.variants:
            fields = v.model_dump(exclude_none=True, exclude={"clear"})
            variants.append(_minor({**fields, **dict.fromkeys(v.clear)}, currency))
        given["variants"] = variants
    if change.remove_variant_ids:
        given["remove_variant_ids"] = change.remove_variant_ids
    if change.add_photos:
        given["add_photos"] = change.add_photos
    try:
        return ProductPatch.model_validate(given)
    except ValidationError as exc:
        raise Refused("invalid", "Invalid change. " + " ".join(input_errors(exc))[:1000]) from None


def _save(turn: Turn, data: SaveProducts, actor: Actor) -> Answer:
    """The products in the order given, so a refusal's "Product n" is the n-th given;
    every change is checked before anything is saved. The counts: `created` (drafts),
    `updated`, and `updated_live`, how many of the updated ones are live. A change of a live
    product (`update_live`) is live at once (require_live)."""
    if data.update_live:
        require_live(OWNER_CHANGES_LIVE)
    items: list = []
    currency = _currency()
    for n, item in enumerate(data.products, start=1):
        new = isinstance(item, NewProduct)
        try:
            if new:
                items.append(_product_in(item, currency))
            else:
                items.append((item.id, _patch(item.patch, currency)))
        except Refused as exc:
            name = item.name if new else item.patch.name or f"id {item.id}"
            raise Refused(exc.code, f"Product {n} ({name[:80]!r}): {exc.message}") from None
    with turn.guarded():
        if not data.update_live:
            catalog.check_none_live(actor, items)
        if data.update_existing:
            items = catalog.as_changes(actor, items, update_live=data.update_live)
        saved = catalog.save_items(actor, items)
    created = sum(isinstance(item, ProductIn) for item in items)
    counts = {
        "created": created,
        "updated": len(items) - created,
        "updated_live": sum(p.status == Product.Status.LIVE for p, _ in saved),
    }
    return ok(
        _data("Saved.", [line for _, line in saved]),
        counts=counts,
        saved=tuple(str(product.pk) for product, _ in saved),
    )


# --- publishing, archiving, stock ------------------------------------------------------------


def _publish(turn: Turn, data: Publish, actor: Actor) -> Answer:
    capabilities.require(actor, PUBLISH)
    if (data.ids is None) == (data.filter is None):
        return error("Give either ids or a filter.")
    with turn.guarded():
        if data.ids is not None:
            moved = catalog.publish(actor, data.ids, strict=True)
        else:
            f = data.filter
            if f.status != "draft":
                return error(NEEDS_A_SELECTION)
            ids = list(
                catalog.matching(
                    ProductFilter(q=f.q, status=f.status, category=f.category)
                ).values_list("pk", flat=True)
            )
            moved = catalog.publish(actor, ids)
    return ok(f"Published {moved} product{'s' if moved != 1 else ''}.")


def _archive(turn: Turn, data: Archive, actor: Actor) -> Answer:
    with turn.guarded():
        moved = catalog.archive(actor, data.ids, strict=True)
    return ok(f"Archived {moved} product{'s' if moved != 1 else ''}.")


def _stock(turn: Turn, data: Stock, actor: Actor) -> Answer:
    with turn.guarded():
        if data.mode == "set":
            movement = stock.set_stock(
                actor, data.variant_id, data.amount, reason=data.reason, note=data.note
            )
        else:
            movement = stock.adjust(
                actor, data.variant_id, data.amount, reason=data.reason, note=data.note
            )
    if movement is None:
        return ok(f"The stock was already {data.amount}; nothing changed.")
    return ok(f"Stock is now {movement.stock_after} ({movement.change:+d}).")


def _scrape(turn: Turn, data: Scrape, actor: Actor) -> Answer:
    with turn.guarded():
        host = scrape_run.start(
            actor, url=data.url, own_shop=data.own_shop, origin_id=turn.origin_id
        )
    return ok(SCRAPING.format(host=host))


def _own_samples(turn: Turn, data: OwnSamples, actor: Actor) -> Answer:
    try:
        found = samples.bring(actor, url=data.url, own_shop=data.own_shop, guarded=turn.guarded)
    except InputRefused as why:
        return error(why.message)
    shown = {
        "live": found.live,
        "already_there": found.there,
        "not_brought": found.missed,
        "notes": found.notes,
    }
    return ok(
        _data(SAMPLED, shown),
        counts={"created": len(found.live), "updated": 0},
        saved=tuple(str(product["id"]) for product in found.live),
    )


def _as_actor(run):
    """A runner `(turn, data, actor)` as a Tool's `run(turn, data)`."""
    return lambda turn, data: run(turn, data, turn.actor)


@cache
def tools() -> list[Tool]:
    """The shop's tools, in a fixed order (the prompt cache holds for each on/off state)."""
    return [
        Tool(
            "shop_find_products",
            "Find the shop's products by words (q), status and category (a slug). Shows up to "
            f"{FOUND_MAX} with their ids, variants (ids, options, SKUs, prices, stock) and the "
            'total; "" means any status or category. Or look products up exactly by `skus` '
            f"and `names` (up to {catalog.LOOKUP_MAX} each), answered compactly. Every answer "
            "lists the shop's categories (slug, name, parent). Free.",
            FindProducts,
            run=_as_actor(_find),
            working=WORKING,
        ),
        Tool(
            "shop_save_products",
            "Create products (as drafts) or change the products the owner named, by id. Only "
            "what the owner asked for: never other products. Photos are media keys (from "
            f"files_to_library or the shop's own), at most {MAX_PHOTOS} a product. Up to "
            f"{SAVE_MAX} products a call, all applied directly. A change to a live product "
            "is on the site at once and needs update_live true: set it when the owner asked "
            "for that product's change. Free.",
            SaveProducts,
            strict=False,
            run=_as_actor(_save),
            working=WORKING,
            currency=_currency,
            price_fields=tuple(PRICE_FIELDS),
        ),
        Tool(
            "shop_publish",
            "Put draft products live: the ids the owner named, or the drafts by a filter "
            "(status draft, narrowed by q or category). Free.",
            Publish,
            strict=False,
            run=_as_actor(_publish),
            working=WORKING,
            live=OWNER_PUBLISHES,
        ),
        Tool(
            "shop_scrape",
            "Copy the products of the shop at `url` as new drafts: names, prices, options "
            "and texts as its pages state them. Products the shop already has are skipped, "
            "never changed. `own_shop`: true only when the owner said it is their own shop "
            "(its photos are then copied too); another shop's photos are never copied, and "
            "its texts are its own words, which you rewrite before the drafts go live. How "
            "it went comes in the chat later. Free.",
            Scrape,
            run=_as_actor(_scrape),
            working=STARTING,
            outside=True,
        ),
        Tool(
            "shop_own_samples",
            "Bring a few products of the owner's own shop at `url` over at once, as its pages "
            f"state them, and put them live: up to {samples.PRODUCTS} with up to "
            f"{samples.PHOTOS} photos each, so that a new site has something to show. Takes up "
            "to a minute. Products the shop has are skipped. The rest come with shop_scrape, "
            "when the owner wants them. Free.",
            OwnSamples,
            run=_as_actor(_own_samples),
            working=STARTING,
            outside=True,
            live=OWNER_BRINGS,
        ),
        Tool(
            "shop_stock",
            "Set a variant's stock (mode set) or change it by a number (mode adjust), with a "
            "reason and an optional note. Only products the owner named. Free.",
            Stock,
            run=_as_actor(_stock),
            working=WORKING,
            live=OWNER_SETS_STOCK,
        ),
        Tool(
            "shop_archive",
            "Archive the products the owner named (off the site, kept with their history). Free.",
            Archive,
            run=_as_actor(_archive),
            working=WORKING,
            live=OWNER_ARCHIVES,
        ),
    ]
