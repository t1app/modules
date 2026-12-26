"""The shop's products: each with its photos and its rows, one for every version a buyer can
choose (a `Variant`). A save is one transaction through the services the chat's tools use:
catalog.py for the product, its rows and their stock, photos.py for the photos."""

from functools import partial

from django.db import transaction
from pydantic import ValidationError
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.content import (
    NEW_ROW,
    Action,
    Can,
    Choice,
    Column,
    ContentType,
    Done,
    Field,
    Filter,
    ListQuery,
    Saved,
)
from takeone_core.contracts.modules import values as settings
from takeone_core.media.images import DISPLAY_SPEC
from takeone_core.media.models import Media
from takeone_core.money import format_amount, parse_amount

from .. import catalog, export
from ..capabilities import EDIT, PUBLISH, STOCK, VIEW
from ..catalog import ProductFilter, ProductIn, ProductPatch
from ..errors import NotFound, Refused
from ..limits import DESCRIPTION_MAX, MAX_OPTIONS, MAX_PHOTOS, MAX_VARIANTS, NAME_MAX
from ..models import Category, Product, ProductPhoto, Variant
from ..photos import VARIANT_GONE, PhotoChange, save_photos
from ..stock import MAX_STOCK
from .ids import number_of

ARCHIVED_ONE = "It has a stock history, so it is archived and not deleted."
ARCHIVED_SOME = "{count} have a stock history, so they are archived and not deleted."
ON_SALE_ALREADY = "This product is on sale already."
DRAFT_ALREADY = "This product isn't on sale."
ARCHIVED_ALREADY = "This product is archived already."
NOT_ARCHIVED = "This product isn't archived."
MAY_NOT_SELL = "You don't have permission to put products on sale or take them off."

# What a field may hold, in words, for where the catalogue's own models refuse it.
NOT_VALID = "This can't be saved as it is."
NO_COUNT = "Write how many there are in stock."
WRONG = {
    "slug": "Write the address with small letters, digits and hyphens, like blue-mug.",
    "tags": "Use at most 40 characters for a tag, without the sign |.",
    "option_names": "Use at most 40 characters for each.",
    "options": "Fill in every option, each with at most 100 characters.",
    "name": f"Give the product a name of at most {NAME_MAX} characters.",
    "sku": "Write the SKU on one line of at most 64 characters.",
    "price": "Write a price that isn't below zero.",
    "was_price": "Write a price that isn't below zero, or none.",
    "stock": f"Use a whole number from 0 to {MAX_STOCK:,}.",
    "low_stock_line": f"Use a whole number from 0 to {MAX_STOCK:,}, or none.",
}
PRICES = {"price": "price_minor", "was_price": "was_price_minor"}  # the catalogue's names
CELLS = {there: here for here, there in PRICES.items()} | {"stock_change": "stock"}

STATUSES = (
    Choice("draft", "Draft", "warn"),
    Choice("live", "On sale", "good"),
    Choice("archived", "Archived"),
)


def _currency() -> str:
    return settings("shop")["currency"]


# --- shown -------------------------------------------------------------------------------------


def _address(media: Media) -> str:
    """The image as the app shows it: smaller when that was made (reading makes nothing)."""
    made = [each for each in media.renditions.all() if each.spec == DISPLAY_SPEC]
    return made[0].url if made else media.file.url


def _price(minor: int | None, currency: str) -> str | None:
    return None if minor is None else format_amount(minor, currency)


def _row(variant: Variant, currency: str) -> dict:
    return {
        "id": str(variant.pk),
        "options": variant.options,
        "price": _price(variant.price_minor, currency),
        "was_price": _price(variant.was_price_minor, currency),
        "stock": variant.stock,
        "sku": variant.sku or "",
        "track_stock": variant.track_stock,
        "low_stock_line": variant.low_stock_line,
    }


def _whole(product: Product) -> dict:
    currency = _currency()
    photos = product.photos.select_related("media").prefetch_related("media__renditions")
    return {
        "id": str(product.pk),
        "currency": currency,
        "name": product.name,
        "description": product.description,
        "photos": [
            {
                "media": photo.media.key,
                "url": _address(photo.media),
                "alt": photo.alt,
                "for": None if photo.variant_id is None else str(photo.variant_id),
            }
            for photo in photos
        ],
        "option_names": product.option_names,
        "variants": [_row(variant, currency) for variant in product.variants.all()],
        "status": product.status,
        "categories": [str(each.pk) for each in product.categories.all()],
        "tags": product.tags,
        "slug": product.slug,
        "seo_title": product.seo_title,
        "seo_description": product.seo_description,
    }


def _first_photos(products: list[Product]) -> dict[int, str]:
    """The address of each product's first photo, by the product's id."""
    photos = ProductPhoto.objects.filter(product__in=products)
    first = photos.order_by("product_id", "order", "pk").distinct("product_id")
    found = first.select_related("media").prefetch_related("media__renditions")
    return {photo.product_id: _address(photo.media) for photo in found}


def _listed(product: Product, currency: str, photo: str | None) -> dict:
    variants = product.variants.all()
    counted = [each.stock for each in variants if each.track_stock]
    return {
        "id": str(product.pk),
        "currency": currency,
        "photo": photo,
        "name": product.name,
        "status": product.status,
        "price": _price(min((each.price_minor for each in variants), default=None), currency),
        "stock": sum(counted) if counted else None,
        "categories": [str(each.pk) for each in product.categories.all()],
        "updated_at": product.updated_at,
    }


def _list(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    category = query.filters.get("categories")
    try:
        inside = category and catalog.get_category(actor, number_of(category)).slug
    except NotFound:
        return [], 0
    wanted = ProductFilter(
        q=query.q,
        status=query.filters.get("status"),
        category=inside or None,
        low_stock=query.filters.get("low_stock", False),
    )
    found, total = catalog.list_products(actor, wanted, page=query.page, per_page=query.per_page)
    currency, photos = _currency(), _first_photos(found)
    return [_listed(each, currency, photos.get(each.pk)) for each in found], total


def _get(actor: Actor, item_id: str) -> dict:
    return _whole(catalog.get_product(actor, number_of(item_id)))


# --- saved -------------------------------------------------------------------------------------


def _wrong(error: ValidationError) -> Refused:
    """What the catalogue's models refused, in words and at its places."""
    places = {}
    for each in error.errors(include_url=False, include_input=False, include_context=False):
        field, *inside = each["loc"]
        if field == "variants" and inside:
            position, *cell = inside
            named = [CELLS.get(each, each) for each in cell[:1]]
            place = ".".join(map(str, (field, position, *named)))
            places[place] = WRONG.get(named[0] if named else field, NOT_VALID)
        elif field == "columns":
            places["variants"] = WRONG["option_names"]
        else:
            places[field] = WRONG.get(field, NOT_VALID)
    return Refused("invalid", " ".join(dict.fromkeys(places.values())), places)


def _named_here(refused: Refused) -> Refused:
    """`refused` with its places as they are called here."""
    places = {}
    for place, words in refused.fields.items():
        start, dot, cell = place.rpartition(".")
        places[f"{start}{dot}{CELLS.get(cell, cell)}"] = words
    refused.fields = places
    return refused


def _variant(n: int, row: dict, currency: str) -> dict:
    """The row that was sent at position `n`, as the catalogue takes it."""
    new = row["id"].startswith(NEW_ROW)
    out = {} if new else {"id": number_of(row["id"])}
    for key, value in row.items():
        if key in PRICES:
            minor = None if value is None else parse_amount(value, currency, ".")
            out[PRICES[key]] = minor
        elif key == "stock" and isinstance(value, dict):  # on what is there by then
            out["stock_change"] = value["to"] - value["from"]
        elif key == "stock" and value is None and not new:
            raise Refused("invalid", NO_COUNT, {f"variants.{n}.stock": NO_COUNT})
        elif key == "stock":
            out["stock"] = value or 0
        elif key != "id":
            out[key] = value
    return out


def _fields(values: dict) -> dict:
    """The fields that were sent, but the photos and the status, as the catalogue takes them."""
    given = {key: values[key] for key in values.keys() - {"photos", "status", "variants"}}
    if "slug" in given:
        given["slug"] = given["slug"] or None  # none: made from the name
    if "categories" in given:
        ids = [number_of(each) for each in given["categories"]]
        slugs = dict(Category.objects.filter(pk__in=ids).values_list("pk", "slug"))
        if slugs.keys() != set(ids):
            words = catalog.CATEGORY_GONE
            raise Refused("invalid", words, {"categories": words})
        given["categories"] = [slugs[each] for each in ids]
    return given


def _photo_changes(sent: list[dict], rows: dict[str, int]) -> list[PhotoChange]:
    """The photos that were sent. `rows`: the ids of the rows that are new, by those they were
    sent with."""
    changes = []
    for n, photo in enumerate(sent):
        given = {"alt": photo["alt"]} if "alt" in photo else {}
        if "for" in photo:
            row = photo["for"]
            given["variant_id"] = row and (rows.get(row) or number_of(row))
            if given["variant_id"] == 0:
                raise Refused("invalid", VARIANT_GONE, {f"photos.{n}.for": VARIANT_GONE})
        changes.append(PhotoChange(photo["media"], **given))
    return changes


def _new_rows(product: Product, sent: list[dict]) -> dict[str, int]:
    """The ids the new ones of the rows `sent` have now, by those they were sent with: they are
    the product's last, in the order they were sent."""
    names = [row["id"] for row in sent if row["id"].startswith(NEW_ROW)]
    ids = list(product.variants.values_list("pk", flat=True))
    return dict(zip(names, ids[len(ids) - len(names) :], strict=True))


def _set_status(actor: Actor, product: Product, status: str) -> None:
    """The status of the (locked) product, as the form has it. What is on sale changes with
    PUBLISH; only putting away is an editor's, as with the actions."""
    if status == product.status:
        return
    selling = "live" in (status, product.status) and status != "archived"
    if selling and PUBLISH not in actor.capabilities:
        raise Refused("not_allowed", MAY_NOT_SELL, {"status": MAY_NOT_SELL})
    if status == "live":
        catalog.publish(actor, [product.pk], archived=True)
    elif status == "archived":
        catalog.archive(actor, [product.pk])
    elif selling:
        catalog.unpublish(actor, [product.pk])
    else:
        catalog.unarchive(actor, [product.pk])


@transaction.atomic
def _add(actor: Actor, values: dict) -> Saved:
    require(actor, EDIT)
    currency, rows = _currency(), values.get("variants", [])
    given = _fields(values)
    try:
        given["variants"] = [_variant(n, row, currency) for n, row in enumerate(rows)]
        product = catalog.create_product(actor, ProductIn.model_validate(given))
        photos = _photo_changes(values.get("photos", []), _new_rows(product, rows))
        save_photos(actor, product.pk, photos)
    except ValidationError as error:
        raise _wrong(error) from None
    except Refused as refused:
        raise _named_here(refused) from None
    _set_status(actor, product, values.get("status", "draft"))
    return Saved(_get(actor, str(product.pk)))


@transaction.atomic
def _edit(actor: Actor, item_id: str, changes: dict) -> Saved:
    require(actor, EDIT)
    product_id, given = number_of(item_id), _fields(changes)
    rows, photos = changes.get("variants", {}), changes.get("photos")
    sent = rows.get("set", [])
    try:
        currency = _currency()
        given["variants"] = [_variant(n, row, currency) for n, row in enumerate(sent)]
        # One that somebody else removed meanwhile is gone, as it should be.
        there = Variant.objects.filter(product_id=product_id).values_list("pk", flat=True)
        if "columns" in rows:
            given["columns"] = rows["columns"]
        leaving = {number_of(each) for each in rows.get("remove", [])}
        given["remove_variant_ids"] = sorted(leaving.intersection(there))
        patch = ProductPatch.model_validate(given)
        product = catalog.update_product(actor, product_id, patch)
        if photos:
            save_photos(
                actor,
                product_id,
                _photo_changes(photos.get("set", []), _new_rows(product, sent)),
                remove=photos.get("remove", []),
                order=photos.get("order") or None,
            )
    except ValidationError as error:
        raise _wrong(error) from None
    except Refused as refused:
        raise _named_here(refused) from None
    if "status" in changes:
        _set_status(actor, product, changes["status"])
    return Saved(_get(actor, item_id))


# --- the actions -------------------------------------------------------------------------------


def _moves(change, already: str):
    def run(actor: Actor, ids: list[str]) -> Done:
        moved = change(actor, [number_of(each) for each in ids])
        if not moved and len(ids) == 1:
            raise Refused("invalid", already)
        return Done(moved)

    return run


def _delete(actor: Actor, ids: list[str]) -> Done:
    if len(ids) == 1:
        gone = catalog.delete_product(actor, number_of(ids[0])) == "deleted"
        return Done(1) if gone else Done(0, ARCHIVED_ONE)
    deleted, archived = catalog.delete_products(actor, [number_of(each) for each in ids])
    if archived == 1:
        return Done(deleted, f"One of them stays. {ARCHIVED_ONE}")
    return Done(deleted, ARCHIVED_SOME.format(count=archived) if archived else "")


_text = partial(Field, kind="text")

PRODUCTS = ContentType(
    key="products",
    one="product",
    many="Products",
    title_field="name",
    currency=_currency,
    empty="No products yet. Add one here, or send the assistant your list.",
    table=export.PRODUCTS,
    search=True,
    fields=(
        _text(key="name", label="Name", required=True, max_length=NAME_MAX),
        Field(key="description", kind="long", label="Description", max_length=DESCRIPTION_MAX),
        Field(
            key="photos",
            kind="photos",
            label="Photos",
            help="The first photo is shown in lists.",
            max_items=MAX_PHOTOS,
            for_rows="variants",
        ),
        Field(
            key="option_names",
            kind="tags",
            label="What the buyer chooses",
            help="Colour or size, for example. Each gets a column below. Leave it empty when "
            "there is only one version.",
            max_items=MAX_OPTIONS,
        ),
        Field(
            key="variants",
            kind="rows",
            label="Options and prices",
            help="One row for each version the buyer can choose.",
            one="option",
            columns_from="option_names",
            min_items=1,
            max_items=MAX_VARIANTS,
            fields=(
                Field(key="price", kind="money", label="Price", required=True),
                Field(key="was_price", kind="money", label="Was"),
                Field(
                    key="track_stock",
                    kind="bool",
                    label="Count stock",
                    default=True,
                    capability=STOCK,
                ),
                Field(
                    key="stock",
                    kind="number",
                    label="In stock",
                    min=0,
                    max=MAX_STOCK,
                    counted=True,
                    default=0,
                    capability=STOCK,
                ),
                _text(key="sku", label="SKU", max_length=64),
                Field(
                    key="low_stock_line",
                    kind="number",
                    label="Low at",
                    min=0,
                    max=MAX_STOCK,
                    capability=STOCK,
                ),
            ),
        ),
        Field(
            key="status",
            kind="choice",
            label="Status",
            choices=STATUSES,
            default="draft",
            aside=True,
        ),
        Field(
            key="categories",
            kind="related",
            label="Categories",
            to="categories",
            many=True,
            aside=True,
        ),
        Field(key="tags", kind="tags", label="Tags", max_items=20, aside=True),
        _text(
            key="slug",
            label="Address",
            help="The end of its page's address. Empty: made from the name. When you change it, "
            "links to the old one stop working.",
            max_length=80,
            aside=True,
        ),
        _text(
            key="seo_title",
            label="Title in search engines",
            help="Empty: the product's name.",
            max_length=70,
            aside=True,
        ),
        Field(
            key="seo_description",
            kind="long",
            label="Description in search engines",
            help="Empty: the start of its description.",
            max_length=160,
            aside=True,
        ),
    ),
    columns=(
        Column(key="photo", kind="photo"),
        Column(key="name"),
        Column(key="status"),
        Column(key="price", label="From", kind="money"),
        Column(key="stock", label="In stock", kind="number", minor=True),
        Column(key="categories", minor=True),
        Column(key="updated_at", label="Changed", kind="datetime", minor=True),
    ),
    filters=(
        Filter(key="status", label="Any status", choices=STATUSES),
        Filter(key="categories", label="Any category", to="categories"),
        Filter(key="low_stock", label="Low stock"),
    ),
    view=Can(VIEW, _list),
    get=_get,
    add=Can(EDIT, _add),
    edit=Can(EDIT, _edit),
    delete=Can(EDIT, _delete),
    actions=(
        Action(
            key="publish",
            label="Put on sale",
            can=Can(PUBLISH, _moves(partial(catalog.publish, archived=True), ON_SALE_ALREADY)),
            when=("status", ("draft", "archived")),
            bulk=True,
        ),
        Action(
            key="unpublish",
            label="Back to draft",
            can=Can(PUBLISH, _moves(catalog.unpublish, DRAFT_ALREADY)),
            when=("status", ("live",)),
            bulk=True,
        ),
        Action(
            key="archive",
            label="Archive",
            can=Can(EDIT, _moves(catalog.archive, ARCHIVED_ALREADY)),
            when=("status", ("draft", "live")),
            bulk=True,
        ),
        Action(
            key="unarchive",
            label="Take out of the archive",
            can=Can(EDIT, _moves(catalog.unarchive, NOT_ARCHIVED)),
            when=("status", ("archived",)),
            bulk=True,
        ),
    ),
)
