"""The catalogue service: the one way every door (the dashboard, the AI's tools, API
keys, the scrape) reads and changes products, variants and categories.

Each function checks that the shop is on, then the actor's capability, then the rules,
each refused with its own `Refused` code. Writes run in one transaction, send stock
through `stock.set_stock` (so every count is in the movement log) and purge the shop's
cache on commit. The input models are shared by the doors; they check shapes and
lengths, and the service checks again what the database alone can't."""

from collections.abc import Collection
from dataclasses import dataclass
from typing import Annotated, Literal, NamedTuple

from django.db import IntegrityError, connection, transaction
from django.db.models import Count as CountOf
from django.db.models import Exists, F, Func, Max, OuterRef, Q, Value
from django.db.models.functions import Lower, Trim
from django.utils import timezone
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.modules import require_enabled
from takeone_core.media.models import Media
from takeone_core.money import MAX_MINOR
from takeone_core.rows import MAX_ID, PER_PAGE, page_at
from takeone_core.text import ONE_LINE

from . import photos, stock
from .capabilities import EDIT, PUBLISH, STOCK, VIEW
from .errors import NotFound, Refused
from .limits import (
    DESCRIPTION_MAX,
    MAX_OPTIONS,
    MAX_PHOTOS,
    MAX_PRODUCTS,
    MAX_VARIANTS,
    NAME_MAX,
    SAVE_MAX,
)
from .models import (
    Category,
    Order,
    OrderNumber,
    Product,
    ProductPhoto,
    StockMovement,
    Variant,
    Wish,
)
from .purge import purge_shop
from .slugs import RESERVED, slug_for
from .stock import MAX_STOCK

# Messages, safe to show.
TOO_MANY_PRODUCTS = f"A shop has at most {MAX_PRODUCTS:,} products."
TOO_MANY_VARIANTS = f"A product has at most {MAX_VARIANTS} variants."
ONE_PLAIN_VARIANT = "A product without options has exactly one variant, with no option values."
OPTIONS_MATCH = "Each variant needs one value for each of the product's options."
NO_VARIANTS = "A product has at least one variant."
SAME_OPTIONS = "Two variants can't have the same option values."
SAME_OPTION_NAME = "Two options can't have the same name."
PRICE_NEGATIVE = "Prices can't be below zero."
SKU_TAKEN = "Another variant already uses the SKU {sku}."
SKU_TWICE = "Two variants can't share the SKU {sku}."
SLUG_TAKEN = "The address {slug} is already in use."
NO_SUCH_CATEGORY = "There's no category {slug}."
NO_SUCH_VARIANT = "Variant {id} isn't one of this product's variants."
VARIANT_HAS_HISTORY = "A variant with stock history can't be removed. Set its stock to 0."
STOCK_LEFT = "Stock can't go below zero: there are {stock} now."
NEW_VARIANT_PRICE = "A new variant needs a price."
NO_PRODUCT = "This product doesn't exist (it may have been deleted)."
NO_CATEGORY = "This category doesn't exist (it may have been deleted)."
CATEGORY_NAME = "Give the category a name of at most 100 characters."
CATEGORY_SEPARATOR = (
    "A category name can't contain | or >: exports use them to separate categories."
)
OPTIONS_CHANGED = "The options were changed meanwhile. Open the product again."
SAY_EVERY_OPTION = (
    "New names for the options need the options of every variant with them, in the order of the "
    "names."
)
# For the place in a form that a refusal is about (`Refused.fields`).
SAY_THE_OPTIONS = "With more than one row, say here what the buyer chooses, like Colour."
OPTION_GONE = "This one was removed meanwhile. Reload the page to go on."
OPTION_STAYS = "{option} has a stock history, so it can't be removed. Set its stock to 0."
CATEGORY_GONE = "One of these categories doesn't exist (it may have been deleted)."
TAG_SEPARATOR = "A tag can't contain |: exports use it to separate tags."
ONE_LEVEL = "Categories nest one level: choose a top-level category as the parent."
HAS_SUBCATEGORIES = "This category has subcategories. Delete them first."
NO_PARENT = "The category to put it under doesn't exist (it may have been deleted)."
BAD_REASON = "Unknown stock reason {reason}."
ORDERS_RECORD = "Only an order records a sale or a cancelled order."
BAD_SOURCE = "Unknown product source {source}."
OPTIONS_DIFFER = "Its options differ from the shop's product's; change that product by hand."
MATCHES_MANY = "It matches {n} products the shop has (by SKU or name); change them by hand."
IT_IS_LIVE = "It is live; not changed."
LIVE_BY_ID = (
    "It is live, so nothing of this save was applied. If the owner asked for this change, "
    "save again with update_live true; else leave it out."
)
TWICE = "It has the SKU or name of an earlier product of this save; give each product once."
TOO_MANY_AT_ONCE = f"Save at most {SAVE_MAX} products at a time."
SOURCE_URL_MAX = 500  # Product.source_url

CATEGORY_NAME_MAX = 100  # Category.name
SLUG_TRIES = 3  # a generated slug taken by a parallel create: pick again
SEARCH_MAX = 200  # the search text, at most
# The advisory lock's key is one 64-bit hash of this text and the website's schema
# (like takeone.modules: and takeone.media.upload:).
PRODUCTS_LOCK = "takeone.shop.products:"


# --- Input -------------------------------------------------------------------------


def _text(most: int, least: int = 0):
    return Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=least, max_length=most)
    ]


Name = _text(NAME_MAX, 1)
SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN, max_length=80)]
OptionName = _text(40, 1)
OptionValue = _text(100, 1)


def _no_bar(tag: str) -> str:
    if "|" in tag:
        raise ValueError(TAG_SEPARATOR)
    return tag


Tag = Annotated[_text(40, 1), AfterValidator(_no_bar)]


def _blank_is_none(value):
    return None if isinstance(value, str) and not value.strip() else value


# One line of printable text (refusals name it back to the owner); blank: no SKU.
Sku = Annotated[
    Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=ONE_LINE),
    ]
    | None,
    BeforeValidator(_blank_is_none),
]
Amount = Annotated[int, Field(strict=True, ge=0, le=MAX_MINOR)]
StrictId = Annotated[int, Field(strict=True)]
Count = Annotated[int, Field(strict=True, ge=0, le=MAX_STOCK)]
Options = Annotated[list[OptionValue], Field(max_length=MAX_OPTIONS)]
OptionNames = Annotated[list[OptionName], Field(max_length=MAX_OPTIONS)]
Tags = Annotated[list[Tag], Field(max_length=20)]
Description = Annotated[str, StringConstraints(max_length=DESCRIPTION_MAX)]
SeoTitle = _text(70)
SeoDescription = _text(160)
# A media key (takeone_core.media.models.new_media_key): photos come as keys, never files.
MediaKey = Annotated[str, StringConstraints(pattern=r"^m/[A-Za-z0-9]{16}$")]
PhotoKeys = Annotated[list[MediaKey], Field(max_length=MAX_PHOTOS)]


class VariantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    options: Options = []
    sku: Sku = None
    price_minor: Amount
    was_price_minor: Amount | None = None
    track_stock: Annotated[bool, Field(strict=True)] = True
    stock: Count = 0
    low_stock_line: Count | None = None


class ProductIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    slug: Slug | None = None  # None: made from the name
    description: Description = ""
    categories: list[Slug] = []
    tags: Tags = []
    seo_title: SeoTitle = ""
    seo_description: SeoDescription = ""
    option_names: OptionNames = []
    variants: Annotated[list[VariantIn], Field(min_length=1, max_length=MAX_VARIANTS)]
    # This website's staged or shop images (photos.attach), shown in this order.
    photos: PhotoKeys = []


def _no_nulls(model: BaseModel, nullable: set[str]) -> BaseModel:
    """A patch leaves out what stays; an explicit null only clears what may be empty."""
    for field in model.model_fields_set - nullable:
        if getattr(model, field) is None:
            raise ValueError(f"{field} can't be empty")
    return model


class VariantPatch(BaseModel):
    """A change to the variant `id`, or a new variant when `id` is missing. `stock` is the new
    count, `stock_change` what is added to the count there is then (negative: taken away)."""

    model_config = ConfigDict(extra="forbid")
    id: StrictId | None = None
    options: Options | None = None
    sku: Sku = None
    price_minor: Amount | None = None
    was_price_minor: Amount | None = None
    track_stock: Annotated[bool, Field(strict=True)] | None = None
    stock: Count | None = None
    stock_change: Annotated[int, Field(strict=True, ge=-MAX_STOCK, le=MAX_STOCK)] | None = None
    low_stock_line: Count | None = None

    @model_validator(mode="after")
    def no_nulls(self):
        return _no_nulls(self, {"id", "sku", "was_price_minor", "low_stock_line"})


class ProductPatch(BaseModel):
    """What changes; everything left out stays. Variants not listed stay as they are. A `slug`
    of null is made from the name. `columns`: the option names the variants' options are written
    for, where somebody else may have changed them meanwhile (a form)."""

    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    slug: Slug | None = None
    description: Description | None = None
    categories: list[Slug] | None = None
    tags: Tags | None = None
    seo_title: SeoTitle | None = None
    seo_description: SeoDescription | None = None
    option_names: OptionNames | None = None
    columns: OptionNames | None = None
    variants: Annotated[list[VariantPatch], Field(max_length=MAX_VARIANTS)] | None = None
    remove_variant_ids: list[StrictId] = []
    add_photos: PhotoKeys = []  # shown after the product's photos (photos.attach)

    @model_validator(mode="after")
    def no_nulls(self):
        return _no_nulls(self, {"slug"})


class ProductFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    q: Annotated[str, StringConstraints(max_length=SEARCH_MAX)] = ""
    status: Literal["draft", "live", "archived"] | None = None
    category: str | None = None  # a slug; its subcategories' products too
    low_stock: bool = False


# --- Helpers -----------------------------------------------------------------------

PRODUCT_FIELDS = ("name", "description", "tags", "seo_title", "seo_description", "option_names")
VARIANT_FIELDS = (
    "options",
    "sku",
    "price_minor",
    "was_price_minor",
    "track_stock",
    "low_stock_line",
)


def _constraint(error: IntegrityError) -> str:
    diag = getattr(error.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None) or ""


def _check_reason(reason: str) -> None:
    if reason in (StockMovement.Reason.SALE, StockMovement.Reason.CANCELLED):
        raise Refused("invalid", ORDERS_RECORD)
    if reason not in StockMovement.Reason.values:
        raise Refused("invalid", BAD_REASON.format(reason=reason))


def lock_products() -> None:
    """Serialize product creation on this website until the current transaction ends,
    so the product limit's count and the insert are one step (an import and the
    dashboard creating at once can't both pass the limit)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s || current_schema(), 0))",
            [PRODUCTS_LOCK],
        )


def _product(product_id: int, *, lock: bool = False) -> Product:
    products = Product.objects.select_for_update() if lock else Product.objects
    try:
        return products.get(pk=product_id)
    except Product.DoesNotExist:
        raise NotFound(NO_PRODUCT) from None


def _category(category_id: int) -> Category:
    try:
        return Category.objects.get(pk=category_id)
    except Category.DoesNotExist:
        raise NotFound(NO_CATEGORY) from None


def _categories(slugs: list[str]) -> list[Category]:
    found = {c.slug: c for c in Category.objects.filter(slug__in=slugs)}
    for slug in slugs:
        if slug not in found:
            words = NO_SUCH_CATEGORY.format(slug=slug)
            raise Refused("invalid", words, {"categories": CATEGORY_GONE})
    return [found[slug] for slug in dict.fromkeys(slugs)]


def _lock_variants(product_ids) -> list[Variant]:
    """The products' variants, their rows locked by id, as a checkout locks them (orders.py):
    two that take several never wait for each other in a circle."""
    found = Variant.objects.select_for_update().filter(product_id__in=product_ids)
    return list(found.order_by("pk"))


class _Sent(NamedTuple):
    """Where a variant is in what was sent ("variants.2"), and the fields it was sent with."""

    place: str
    fields: Collection[str]


Places = dict[int, _Sent]  # by `id()` of the Variant; one that wasn't sent isn't in it


def _refused(code: str, message: str, places: Places, cell: str, *variants: Variant) -> Refused:
    """A refusal about `cell` of the first of `variants` that was sent with it."""
    sent = [places[id(v)] for v in variants if id(v) in places]
    sent.sort(key=lambda each: cell not in each.fields)
    return Refused(code, message, {f"{sent[0].place}.{cell}" if sent else "variants": message})


def _check_variants(
    option_names: list[str],
    variants: list[Variant],
    places: Places,
    *,
    leaving: Collection[int] = (),
) -> None:
    """The rules for a product's whole set of variants, as it will be. `leaving` are
    variants removed in the same change (their SKUs are free again)."""
    if not variants:
        raise Refused("invalid", NO_VARIANTS, {"variants": NO_VARIANTS})
    if len(variants) > MAX_VARIANTS:
        raise Refused("limit_variants", TOO_MANY_VARIANTS, {"variants": TOO_MANY_VARIANTS})
    if len(set(option_names)) != len(option_names):
        raise Refused("invalid", SAME_OPTION_NAME, {"option_names": SAME_OPTION_NAME})
    if not option_names and (len(variants) != 1 or variants[0].options):
        raise Refused("invalid", ONE_PLAIN_VARIANT, {"option_names": SAY_THE_OPTIONS})
    options: dict[tuple, Variant] = {}
    skus: dict[str, Variant] = {}
    for v in variants:
        if len(v.options) != len(option_names):
            raise _refused("invalid", OPTIONS_MATCH, places, "options", v)
        if other := options.get(tuple(v.options)):
            raise _refused("invalid", SAME_OPTIONS, places, "options", v, other)
        options[tuple(v.options)] = v
        for cell in ("price_minor", "was_price_minor"):
            if (getattr(v, cell) or 0) < 0:
                raise _refused("invalid", PRICE_NEGATIVE, places, cell, v)
        if other := skus.get(v.sku):
            message = SKU_TWICE.format(sku=v.sku)
            raise _refused("duplicate_sku", message, places, "sku", v, other)
        if v.sku:
            skus[v.sku] = v
    ours = {v.pk for v in variants if v.pk} | set(leaving)
    taken = Variant.objects.filter(sku__in=skus).exclude(pk__in=ours).first()
    if taken:
        message = SKU_TAKEN.format(sku=taken.sku)
        raise _refused("duplicate_sku", message, places, "sku", skus[taken.sku])


def _make_room(changed: dict[int, list[str]]) -> None:
    """Take the SKUs and options that change away from the variants (id: its changed fields)
    first: the rows are saved one by one, and two may trade theirs."""
    rows = Variant.objects
    rows.filter(pk__in=[pk for pk, fields in changed.items() if "sku" in fields]).update(sku=None)
    for pk, fields in changed.items():
        if "options" in fields:
            # A number: like no other row's texts. Row by row, with the value written out: Citus
            # refuses an UPDATE that works JSON out from a column.
            rows.filter(pk=pk).update(options=[pk])


def _save_variant(variant: Variant, places: Places, fields: list[str] | None = None) -> None:
    """Insert or update (`fields` only: never the stock, which `stock` owns)."""
    try:
        with transaction.atomic():
            variant.save(update_fields=fields)
    except IntegrityError as error:
        constraint = _constraint(error)
        if constraint == "shop_variant_sku_unique":  # taken by a parallel change
            message = SKU_TAKEN.format(sku=variant.sku)
            raise _refused("duplicate_sku", message, places, "sku", variant) from None
        if constraint == "shop_variant_options_unique":
            raise _refused("invalid", SAME_OPTIONS, places, "options", variant) from None
        raise


def _slug_taken(slug: str) -> Refused:
    message = SLUG_TAKEN.format(slug=slug)
    return Refused("duplicate_slug", message, {"slug": message})


def _same_names(some: list[str], others: list[str]) -> bool:
    return [name.casefold() for name in some] == [name.casefold() for name in others]


def _changes_counting(variant: Variant, given: VariantIn | VariantPatch) -> bool:
    """Whether `given` changes how the variant's stock is counted, which needs STOCK."""
    fields = {"track_stock", "low_stock_line"} & given.model_fields_set
    return any(getattr(given, field) != getattr(variant, field) for field in fields)


def _insert_with_slug(row, name: str, typed: str | None, prefix: str):
    """Insert `row` (a Product or Category) under the slug `typed`, or one made from
    `name`. A typed slug in use is refused; a made one is picked again if a parallel
    create took it first."""
    model = type(row)

    def taken(slug: str) -> bool:
        return slug in RESERVED or model.objects.filter(slug=slug).exists()

    for _ in range(SLUG_TRIES):
        row.slug = typed or slug_for(name, taken, prefix)
        if typed and taken(typed):
            break
        try:
            with transaction.atomic():
                row.save(force_insert=True)
            return row
        except IntegrityError as error:
            if "slug" not in _constraint(error):
                raise
            if typed:
                break
    raise _slug_taken(row.slug)


@dataclass(frozen=True)
class _StockChange:
    """What a save does to a variant's stock: its new count, or what is added."""

    variant: Variant
    count: int
    added: bool = False


def _change_stock(actor: Actor, changes: list[_StockChange], reason: str, places: Places) -> None:
    for change in changes:
        run = stock.adjust if change.added else stock.set_stock
        try:
            run(actor, change.variant.pk, change.count, reason=reason)
        except Refused as refused:
            message = refused.message
            if refused.code == "stock_negative":
                message = STOCK_LEFT.format(stock=change.variant.stock)
            raise _refused(refused.code, message, places, "stock", change.variant) from None


# --- Products ----------------------------------------------------------------------


def create_product(
    actor: Actor,
    data: ProductIn,
    *,
    source: str = "manual",
    source_url: str = "",
    publish: bool = False,
    stock_reason: str = "manual",
) -> Product:
    """A new product, a draft unless `publish` (which needs PUBLISH). Initial stock is
    recorded as stock movements; it needs STOCK, and so does a variant that isn't counted or
    has a low-stock line."""
    require_enabled("shop")
    require(actor, EDIT)
    if publish:
        require(actor, PUBLISH)
    fresh = Variant()
    if any(v.stock or _changes_counting(fresh, v) for v in data.variants):
        require(actor, STOCK)
    _check_reason(stock_reason)
    if source not in Product.Source.values or len(source_url) > SOURCE_URL_MAX:
        raise Refused("invalid", BAD_SOURCE.format(source=source))
    with transaction.atomic():
        lock_products()
        if Product.objects.count() >= MAX_PRODUCTS:
            raise Refused("limit_products", TOO_MANY_PRODUCTS)
        categories = _categories(data.categories)
        variants = [
            Variant(order=i, **{f: getattr(v, f) for f in VARIANT_FIELDS})
            for i, v in enumerate(data.variants)
        ]
        places = {id(v): _Sent(f"variants.{i}", VARIANT_FIELDS) for i, v in enumerate(variants)}
        _check_variants(data.option_names, variants, places)
        product = Product(
            **{f: getattr(data, f) for f in PRODUCT_FIELDS},
            status=Product.Status.LIVE if publish else Product.Status.DRAFT,
            published_at=timezone.now() if publish else None,
            source=source,
            source_url=source_url,
        )
        _insert_with_slug(product, data.name, data.slug, "product")
        product.categories.set(categories)
        for variant in variants:
            variant.product = product
            _save_variant(variant, places)
        counted = zip(variants, data.variants, strict=True)
        changes = [_StockChange(v, given.stock) for v, given in counted if given.stock]
        _change_stock(actor, changes, stock_reason, places)
        photos.attach(actor, product.pk, data.photos)
        purge_shop()
    return product


def update_product(
    actor: Actor, product_id: int, data: ProductPatch, *, stock_reason: str = "manual"
) -> Product:
    """Change what `data` names. A changed stock count is recorded as a stock movement; it
    needs STOCK, and so does how the stock is counted. A variant with stock history can't be
    removed. Options never end up under another name than they were written for: they are
    refused when the names aren't `data.columns` any more, and new names come with the options
    of every variant."""
    require_enabled("shop")
    require(actor, EDIT)
    _check_reason(stock_reason)
    given = data.model_fields_set
    with transaction.atomic():
        product = _product(product_id, lock=True)
        existing = {v.pk: v for v in _lock_variants([product.pk])}
        names = product.option_names
        for field in set(PRODUCT_FIELDS) & given:
            setattr(product, field, getattr(data, field))
        renamed = not _same_names(names, product.option_names)
        written = any("options" in patch.model_fields_set for patch in data.variants or [])
        if written and data.columns is not None:
            if not _same_names(data.columns, product.option_names):
                raise Refused("options_changed", OPTIONS_CHANGED, {"variants": OPTIONS_CHANGED})
        if "slug" in given and data.slug is None:
            others = Product.objects.exclude(pk=product.pk)
            product.slug = slug_for(
                product.name,
                lambda slug: slug in RESERVED or others.filter(slug=slug).exists(),
                "product",
            )
        elif "slug" in given and data.slug != product.slug:
            if data.slug in RESERVED or Product.objects.filter(slug=data.slug).exists():
                raise _slug_taken(data.slug)
            product.slug = data.slug

        leaving = set(data.remove_variant_ids)
        if unknown := sorted(leaving - existing.keys()):
            raise Refused("invalid", NO_SUCH_VARIANT.format(id=unknown[0]))
        moved = StockMovement.objects.filter(variant_id__in=leaving).first()
        if moved:
            option = " / ".join(existing[moved.variant_id].options) or product.name
            where = {"variants": OPTION_STAYS.format(option=option)}
            raise Refused("has_history", VARIANT_HAS_HISTORY, where)

        staying = {pk: v for pk, v in existing.items() if pk not in leaving}
        changed: dict[int, list[str]] = {}
        added: list[Variant] = []
        counts: list[_StockChange] = []
        counting = False
        places: Places = {}
        next_order = max((v.order for v in existing.values()), default=-1) + 1
        for n, patch in enumerate(data.variants or []):
            place = f"variants.{n}"
            fields = [f for f in VARIANT_FIELDS if f in patch.model_fields_set]
            if patch.id is None:
                if patch.price_minor is None:
                    where = {f"{place}.price_minor": NEW_VARIANT_PRICE}
                    raise Refused("invalid", NEW_VARIANT_PRICE, where)
                counting |= _changes_counting(Variant(), patch)
                variant = Variant(
                    product=product, order=next_order, **{f: getattr(patch, f) for f in fields}
                )
                next_order += 1
                added.append(variant)
            else:
                variant = staying.get(patch.id)
                if variant is None:
                    message = NO_SUCH_VARIANT.format(id=patch.id)
                    raise Refused("invalid", message, {place: OPTION_GONE})
                counting |= _changes_counting(variant, patch)
                for field in fields:
                    setattr(variant, field, getattr(patch, field))
                changed.setdefault(variant.pk, []).extend(fields)
            places[id(variant)] = _Sent(place, patch.model_fields_set)
            if "stock" in patch.model_fields_set and patch.stock != variant.stock:
                counts.append(_StockChange(variant, patch.stock))  # a new one's starts at 0
            if patch.stock_change:
                counts.append(_StockChange(variant, patch.stock_change, added=True))
        if counts or counting:
            require(actor, STOCK)

        after = [*staying.values(), *added]
        _check_variants(product.option_names, after, places, leaving=leaving)
        if renamed and any(
            id(v) not in places or "options" not in places[id(v)].fields for v in after
        ):
            raise Refused("invalid", SAY_EVERY_OPTION, {"variants": SAY_EVERY_OPTION})
        try:
            with transaction.atomic():
                product.save()
        except IntegrityError as error:
            if "slug" not in _constraint(error):
                raise
            raise _slug_taken(product.slug) from None
        if "categories" in given:
            product.categories.set(_categories(data.categories))
        if leaving:
            Variant.objects.filter(pk__in=leaving).delete()
        _make_room(changed)
        for pk, fields in changed.items():
            if fields:
                _save_variant(staying[pk], places, list(dict.fromkeys(fields)))
        for variant in added:
            _save_variant(variant, places)
        _change_stock(actor, counts, stock_reason, places)
        photos.attach(actor, product.pk, data.add_photos)
        purge_shop()
    return product


def save_items(
    actor: Actor, items: list[ProductIn | tuple[int, ProductPatch]]
) -> list[tuple[Product, str]]:
    """Create (as drafts) and change products in one transaction, all or none: a
    ProductIn is a new product, `(id, patch)` a change. At most SAVE_MAX; per item, in
    order, the product and a line (`Created draft …` / `Updated …`).

    Locks first, in a fixed order, before any item runs: the product limit's lock (when
    it creates), then the edited products' rows by id and all their variants', so a photo's
    upload lock (taken by `photos.attach` for staged images) always comes after them, as in
    `add_photo`. Otherwise a batch holding the upload lock would wait for its next product's
    row while an upload to that product waits for the upload lock."""
    require_enabled("shop")
    require(actor, EDIT)
    if len(items) > SAVE_MAX:
        raise Refused("invalid", TOO_MANY_AT_ONCE)
    edited = sorted({item[0] for item in items if not isinstance(item, ProductIn)})
    saved: list[tuple[Product, str]] = []
    with transaction.atomic():
        if len(edited) < len(items):
            lock_products()
        possible = [pk for pk in edited if 0 < pk <= MAX_ID]
        products = Product.objects.select_for_update().filter(pk__in=possible).order_by("pk")
        names = dict(products.values_list("pk", "name"))
        _lock_variants(names)
        for n, item in enumerate(items, start=1):
            try:
                if isinstance(item, ProductIn):
                    made = create_product(actor, item)
                    saved.append((made, f"Created draft {made.pk} {made.name!r}."))
                else:
                    product_id, patch = item
                    changed = update_product(actor, product_id, patch)
                    saved.append((changed, f"Updated {changed.pk} {changed.name!r}."))
            except Refused as exc:
                exc.message = f"{item_label(n, item, names)}: {exc.message}"
                exc.args = (exc.message,)
                raise
    return saved


def item_label(n: int, item: ProductIn | tuple[int, ProductPatch], names: dict) -> str:
    """`Product n ('Its name')`: which item of a save a refusal is about (n counts from
    1, in the order given; a change is named by its patch's name, else the stored one,
    else its id)."""
    if isinstance(item, ProductIn):
        name = item.name
    else:
        product_id, patch = item
        name = patch.name or names.get(product_id) or f"id {product_id}"
    return f"Product {n} ({name[:80]!r})"


def _set_status(
    actor: Actor,
    ids: list[int],
    capability: str,
    before: list[str],
    after: str,
    *,
    strict: bool = False,
) -> int:
    """Move the products `ids` that are in a `before` status to `after`; how many.
    Ids naming nothing are skipped, or refused (NotFound) when `strict`."""
    require_enabled("shop")
    require(actor, capability)
    now = timezone.now()
    changes = {"status": after, "updated_at": now}
    if after == Product.Status.LIVE:
        changes["published_at"] = now
    possible = {pk for pk in ids if 0 < pk <= MAX_ID}  # an IN beyond bigint would fail
    with transaction.atomic():
        products = Product.objects.filter(pk__in=possible)
        if strict and (len(possible) != len(set(ids)) or products.count() != len(possible)):
            raise NotFound(NO_PRODUCT)
        moved = products.filter(status__in=before).update(**changes)
        if moved:
            purge_shop()
    return moved


def publish(actor: Actor, ids: list[int], *, strict: bool = False, archived: bool = False) -> int:
    """Put drafts live; with `archived`, archived products too."""
    before = [Product.Status.DRAFT, *([Product.Status.ARCHIVED] if archived else [])]
    return _set_status(actor, ids, PUBLISH, before, Product.Status.LIVE, strict=strict)


def unpublish(actor: Actor, ids: list[int], *, strict: bool = False) -> int:
    """Take live products off sale: drafts again."""
    return _set_status(
        actor, ids, PUBLISH, [Product.Status.LIVE], Product.Status.DRAFT, strict=strict
    )


def archive(actor: Actor, ids: list[int], *, strict: bool = False) -> int:
    """Put drafts and live products away (off the site, kept with their history)."""
    before = [Product.Status.DRAFT, Product.Status.LIVE]
    return _set_status(actor, ids, EDIT, before, Product.Status.ARCHIVED, strict=strict)


def unarchive(actor: Actor, ids: list[int], *, strict: bool = False) -> int:
    """Take products out of the archive, as drafts: what `archive` did, undone by who may."""
    return _set_status(
        actor, ids, EDIT, [Product.Status.ARCHIVED], Product.Status.DRAFT, strict=strict
    )


def with_history() -> Exists:
    """For product querysets: some variant has a stock movement."""
    return Exists(StockMovement.objects.filter(variant__product=OuterRef("pk")))


def delete_product(actor: Actor, product_id: int) -> Literal["deleted", "archived"]:
    """Delete the product and the images only it shows, or archive it when its stock has
    history (the log stays)."""
    require_enabled("shop")
    require(actor, EDIT)
    with transaction.atomic():
        product = _product(product_id, lock=True)
        _lock_variants([product.pk])  # no stock change until the product is gone
        if Product.objects.filter(pk=product.pk).filter(with_history()).exists():
            product.status = Product.Status.ARCHIVED
            product.save(update_fields=["status", "updated_at"])
            outcome = "archived"
        else:
            images = list(product.photos.values_list("media_id", flat=True))
            product.delete()
            photos.forget(images)
            outcome = "deleted"
        purge_shop()
    return outcome


def delete_products(actor: Actor, ids: Collection[int]) -> tuple[int, int]:
    """`delete_product` for those of `ids` that are there: how many were deleted, and how many
    archived. All locked first, in one order."""
    require_enabled("shop")
    require(actor, EDIT)
    with transaction.atomic():
        found = Product.objects.select_for_update().filter(pk__in=ids).order_by("pk")
        there = list(found.values_list("pk", flat=True))
        _lock_variants(there)
        outcomes = [delete_product(actor, pk) for pk in there]
    return outcomes.count("deleted"), outcomes.count("archived")


def get_product(actor: Actor, product_id: int) -> Product:
    require_enabled("shop")
    require(actor, VIEW)
    return _product(product_id)


def matching(f: ProductFilter):
    """The products matching `f`, newest first (no capability check: callers do it)."""
    products = Product.objects.all()
    if f.q.strip():
        q = f.q.strip()
        products = products.filter(
            Q(name__icontains=q)
            | Q(slug__icontains=q)
            | Q(pk__in=Variant.objects.filter(sku__icontains=q).values("product_id"))
        )
    if f.status:
        products = products.filter(status=f.status)
    if f.category:
        products = products.filter(
            pk__in=Product.categories.through.objects.filter(
                Q(category__slug=f.category) | Q(category__parent__slug=f.category)
            ).values("product_id")
        )
    if f.low_stock:
        products = products.filter(pk__in=stock.low_stock_variants().values("product_id"))
    return products.order_by("-created_at", "-pk")


def list_products(
    actor: Actor, f: ProductFilter, *, page: int = 1, per_page: int = PER_PAGE
) -> tuple[list[Product], int]:
    """One page of the products matching `f` (the last one when there is no such page), and
    how many match in all."""
    require_enabled("shop")
    require(actor, VIEW)
    products = matching(f)
    total = products.count()
    rows = page_at(page, per_page, total=total).rows
    return list(products.prefetch_related("variants", "categories")[rows]), total


# --- Categories --------------------------------------------------------------------


def _category_name(name: str) -> str:
    name = name.strip() if isinstance(name, str) else ""
    if not name or len(name) > CATEGORY_NAME_MAX:
        raise Refused("invalid", CATEGORY_NAME, {"name": CATEGORY_NAME})
    if "|" in name or ">" in name:  # exports (and a scrape's rows) split on them
        raise Refused("invalid", CATEGORY_SEPARATOR, {"name": CATEGORY_SEPARATOR})
    return name


LOOKUP_MAX = 100  # SKUs, and names, one lookup takes
LOOKUP_FOUND_MAX = 300  # products one lookup returns, at most


def lookup_products(actor: Actor, skus: list[str], names: list[str]) -> list[Product]:
    """The products with a variant whose SKU is exactly one of `skus`, or whose name is
    one of `names` (ignoring case and extra spaces), any status, by id: at most
    LOOKUP_FOUND_MAX (a name many products share can't flood the answer)."""
    require_enabled("shop")
    require(actor, VIEW)
    if len(skus) > LOOKUP_MAX or len(names) > LOOKUP_MAX:
        raise Refused("invalid", f"Look up at most {LOOKUP_MAX} SKUs and {LOOKUP_MAX} names.")
    wanted = {" ".join(n.split()).lower() for n in names if n.strip()}
    found = Product.objects.annotate(lower_name=Lower("name")).filter(
        Q(variants__sku__in=[s for s in skus if s]) | Q(lower_name__in=wanted)
    )
    ids = list(found.values_list("pk", flat=True).distinct().order_by("pk")[:LOOKUP_FOUND_MAX])
    return list(Product.objects.filter(pk__in=ids).order_by("pk").prefetch_related("variants"))


def _key(name: str) -> str:
    return " ".join(name.split()).lower()


def _named(keys: set[str]):
    """The products whose name is one of `keys` (_key: spaces collapsed, lower case), the
    stored name collapsed the same way in the database."""
    spaced = Func(F("name"), Value(r"\s+"), Value(" "), Value("g"), function="regexp_replace")
    return Product.objects.annotate(name_key=Lower(Trim(spaced))).filter(name_key__in=keys)


def _live(ids: set[int]):
    """Those of the products `ids` that are live."""
    return Product.objects.filter(pk__in=ids, status=Product.Status.LIVE)


def check_none_live(actor: Actor, items: list[ProductIn | tuple[int, ProductPatch]]) -> None:
    """Refuses (naming the item, LIVE_BY_ID) a save's change by id of a live product: for
    a caller acting for the owner, who hasn't said that they asked for it."""
    require_enabled("shop")
    require(actor, EDIT)
    ids = {item[0] for item in items if not isinstance(item, ProductIn)}
    live = _live({pk for pk in ids if 0 < pk <= MAX_ID})
    names = dict(live.values_list("pk", "name"))
    for n, item in enumerate(items, start=1):
        if not isinstance(item, ProductIn) and item[0] in names:
            stored = f"Product {n} ({names[item[0]][:80]!r})"
            raise Refused("live", f"{stored}: {LIVE_BY_ID}")


def as_changes(
    actor: Actor,
    items: list[ProductIn | tuple[int, ProductPatch]],
    *,
    update_live: bool = False,
) -> list[ProductIn | tuple[int, ProductPatch]]:
    """`items` (a save's, in order) with each new product the shop already has turned
    into a change of it, so a sheet sent again changes its products instead of doubling
    them. A new product is the shop's when a variant of one shop product has one of its
    SKUs, else when one shop product has its name (ignoring case and extra spaces).
    The change sets what the new product gave (name, description, categories, tags, SEO
    texts) and its variants: one with the same SKU, else the same options (ignoring
    case), gets the prices and stock given; any other is added. Its photos go on a
    product that has none (MAX_PHOTOS at most); a product with photos keeps its own, and
    the staged ones it was given stay unadopted (the caller sees them still staged). The
    address and other variants stay. A live product changes only with `update_live` (the
    owner asked for it): nothing goes live without them. Refused, naming the item
    (`item_label`): a live product without it (IT_IS_LIVE), options named otherwise
    than the product's (OPTIONS_DIFFER), more than one product matching (MATCHES_MANY), or
    the SKU or name of an earlier new product of the same save (TWICE: the second would
    change the first, or be made twice)."""
    require_enabled("shop")
    require(actor, VIEW)
    new = [item for item in items if isinstance(item, ProductIn)]
    skus = {v.sku for item in new for v in item.variants if v.sku}
    by_sku = dict(Variant.objects.filter(sku__in=skus).values_list("sku", "product_id"))
    wanted = {_key(item.name) for item in new}
    by_name: dict[str, list[int]] = {}
    for pk, name in _named(wanted).values_list("pk", "name"):
        by_name.setdefault(_key(name), []).append(pk)
    found_ids = set(by_sku.values()).union(*by_name.values())
    live = set() if update_live else set(_live(found_ids).values_list("pk", flat=True))
    matches: list[int | None] = []  # per item: the shop's product it changes
    earlier: set[str] = set()  # the SKUs and names of this save's new products so far
    for n, item in enumerate(items, start=1):
        if not isinstance(item, ProductIn):
            matches.append(None)
            continue
        keys = {f"sku:{v.sku}" for v in item.variants if v.sku} | {f"name:{_key(item.name)}"}
        if keys & earlier:
            raise Refused("invalid", f"{item_label(n, item, {})}: {TWICE}")
        earlier |= keys
        matched = sorted({by_sku[v.sku] for v in item.variants if v.sku in by_sku})
        if not matched:
            matched = by_name.get(_key(item.name), [])
        if len(matched) > 1:
            label = item_label(n, item, {})
            raise Refused("invalid", f"{label}: {MATCHES_MANY.format(n=len(matched))}")
        if matched and matched[0] in live:
            raise Refused("live", f"{item_label(n, item, {})}: {IT_IS_LIVE}")
        matches.append(matched[0] if matched else None)
    out: list[ProductIn | tuple[int, ProductPatch]] = []
    for n, (item, product_id) in enumerate(zip(items, matches, strict=True), start=1):
        if product_id is None:
            out.append(item)
            continue
        try:
            out.append((product_id, _change_of(product_id, item)))
        except Refused as exc:
            raise Refused(exc.code, f"{item_label(n, item, {})}: {exc.message}") from None
    return out


_PRODUCT_CHANGES = ("name", "description", "categories", "tags", "seo_title", "seo_description")
_VARIANT_CHANGES = ("price_minor", "was_price_minor", "track_stock", "stock", "low_stock_line")


def _change_of(product_id: int, item: ProductIn) -> ProductPatch:
    """The change that makes the product `product_id` what `item` gives (as_changes)."""
    product = Product.objects.prefetch_related("variants").get(pk=product_id)
    if [n.lower() for n in item.option_names] != [n.lower() for n in product.option_names]:
        raise Refused("invalid", OPTIONS_DIFFER)
    stored = list(product.variants.all())
    skus = {v.sku: v for v in stored if v.sku}
    options = {tuple(o.lower() for o in v.options): v for v in stored}
    variants = []
    for v in item.variants:
        given = v.model_fields_set
        found = skus.get(v.sku) if v.sku else None
        found = found or options.get(tuple(o.lower() for o in v.options))
        changes = {f: getattr(v, f) for f in _VARIANT_CHANGES if f in given}
        if found is None:
            variants.append(
                {**changes, "options": v.options, "sku": v.sku, "price_minor": v.price_minor}
            )
            continue
        if v.sku and v.sku != found.sku:
            changes["sku"] = v.sku
        variants.append({"id": found.pk, **changes})
    given = item.model_fields_set
    fields = {f: getattr(item, f) for f in _PRODUCT_CHANGES if f in given}
    if item.photos and not product.photos.exists():
        fields["add_photos"] = item.photos[:MAX_PHOTOS]
    return ProductPatch.model_validate({**fields, "variants": variants})


def list_categories(actor: Actor) -> list[Category]:
    """Every category, in the owner's order."""
    require_enabled("shop")
    require(actor, VIEW)
    return list(Category.objects.all())


def get_category(actor: Actor, category_id: int) -> Category:
    require_enabled("shop")
    require(actor, VIEW)
    return _category(category_id)


def products_by_category(actor: Actor) -> dict[int, int]:
    """How many products each category has itself, in any status; one without any isn't in
    it."""
    require_enabled("shop")
    require(actor, VIEW)
    inside = Product.categories.through.objects.values("category_id")
    return dict(inside.annotate(products=CountOf("pk")).values_list("category_id", "products"))


def create_category(actor: Actor, name: str, parent_id: int | None = None) -> Category:
    """A new category, last in order; under a top-level `parent_id`, or top-level."""
    require_enabled("shop")
    require(actor, EDIT)
    name = _category_name(name)
    with transaction.atomic():
        parent = None
        if parent_id is not None:
            parent = Category.objects.filter(pk=parent_id).first()
            if parent is None:
                raise Refused("invalid", NO_PARENT, {"parent": NO_PARENT})
            if parent.parent_id is not None:
                raise Refused("invalid", ONE_LEVEL, {"parent": ONE_LEVEL})
        last = Category.objects.aggregate(last=Max("order"))["last"]
        category = Category(name=name, parent=parent, order=0 if last is None else last + 1)
        _insert_with_slug(category, name, None, "category")
        purge_shop()
    return category


def rename_category(actor: Actor, category_id: int, name: str) -> Category:
    """A new name; the address (slug) stays."""
    require_enabled("shop")
    require(actor, EDIT)
    name = _category_name(name)
    with transaction.atomic():
        category = _category(category_id)
        category.name = name
        category.save(update_fields=["name"])
        purge_shop()
    return category


ALREADY_FIRST = "{name} is already the first."
ALREADY_LAST = "{name} is already the last."


def move_category(actor: Actor, category_id: int, direction: Literal["up", "down"]) -> None:
    """Swap the category with its neighbour among the same parent's (top-level ones among
    the top-level, subcategories among their parent's): earlier for "up", later for
    "down". Refused at either end. The rows are locked in id order (moves at once wait
    for each other, never in a circle) and put in order after: a sort in the query would
    use the positions from before the wait."""
    require_enabled("shop")
    require(actor, EDIT)
    with transaction.atomic():
        category = _category(category_id)
        locked = Category.objects.select_for_update().filter(parent_id=category.parent_id)
        siblings = sorted(locked.order_by("pk"), key=lambda c: (c.order, c.pk))
        at = next((i for i, c in enumerate(siblings) if c.pk == category.pk), None)
        if at is None:  # deleted while this waited
            raise NotFound(NO_CATEGORY)
        to = at - 1 if direction == "up" else at + 1
        if not 0 <= to < len(siblings):
            message = ALREADY_FIRST if direction == "up" else ALREADY_LAST
            raise Refused("invalid", message.format(name=category.name))
        slots = sorted(c.order for c in siblings)
        if len(set(slots)) < len(slots):  # a tie: number them afresh
            slots = list(range(len(siblings)))
        siblings[at], siblings[to] = siblings[to], siblings[at]
        for slot, sibling in zip(slots, siblings, strict=True):
            sibling.order = slot
        Category.objects.bulk_update(siblings, ["order"])
        purge_shop()


def delete_category(actor: Actor, category_id: int) -> None:
    """Delete the category; its products lose it. Refused while it has subcategories."""
    require_enabled("shop")
    require(actor, EDIT)
    with transaction.atomic():
        category = _category(category_id)
        if category.children.exists():
            raise Refused("invalid", HAS_SUBCATEGORIES)
        category.delete()
        purge_shop()


def delete_categories(actor: Actor, ids: list[int]) -> tuple[int, int]:
    """Delete those of `ids` that are there, subcategories first, so that a category can go
    together with its own. How many were deleted, and how many were kept because they still
    have subcategories."""
    require_enabled("shop")
    require(actor, EDIT)
    deleted = kept = 0
    with transaction.atomic():
        found = Category.objects.filter(pk__in=ids)
        for category in sorted(found, key=lambda c: c.parent_id is None):
            if category.children.exists():
                kept += 1
            else:
                category.delete()
                deleted += 1
        purge_shop()
    return deleted, kept


# --- The module's data -------------------------------------------------------------


def delete_shop_data() -> None:
    """Delete everything the shop stored on this website: the visitors' wishes, its
    orders, the stock log (before the variants: it protects them), photos, products with
    their variants, categories, and the shop pool's images (their files go once the
    deletion commits). The general media library stays. The declaration's `data.delete`: the
    modules service has checked the capability, the confirmation and that the shop is
    off."""
    with transaction.atomic():
        Wish.objects.all().delete()
        Order.objects.all().delete()  # with their lines
        OrderNumber.objects.all().delete()
        StockMovement.objects.purge_for_shop_data()
        ProductPhoto.objects.all().delete()
        Product.objects.all().delete()
        Category.objects.all().delete()
        Media.objects.filter(pool="shop").delete()
        purge_shop()
