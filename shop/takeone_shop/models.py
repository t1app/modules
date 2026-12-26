"""The catalogue, per website (a tenant app): categories, products, their variants and
photos, and the append-only stock log. No link to the platform's tables: people and API
keys are plain ids (the sharding rule). Money is whole minor units in the shop's
currency (`takeone_core.money`); the rules live in the service layer, and the database keeps
the ones it can (stock and amounts at zero or above, SKUs unique when set, at most
three option names)."""

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import BooleanField, Case, CharField, Func, IntegerField, Q, Value, When
from django.db.models.lookups import Exact, LessThanOrEqual

from .limits import DESCRIPTION_MAX, MAX_OPTIONS, NAME_MAX

ONE_LEVEL = "Categories nest one level: choose a top-level category as the parent."
HAS_CHILDREN = "This category has its own subcategories, so it can't have a parent."
OWN_PARENT = "A category can't be its own parent."
TOO_MANY_OPTIONS = f"A product has at most {MAX_OPTIONS} options."
NOT_A_TEXT_LIST = "Use a list of texts."
APPEND_ONLY = "stock movements are append-only"


class JsonbTypeof(Func):
    function = "jsonb_typeof"
    output_field = CharField()


class JsonbArrayLength(Func):
    function = "jsonb_array_length"
    output_field = IntegerField()


def _text_list_refusal(value, most: int) -> str | None:
    """Why `value` isn't a list of at most `most` texts, or None."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return NOT_A_TEXT_LIST
    if len(value) > most:
        return TOO_MANY_OPTIONS
    return None


class Category(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=60, unique=True)
    parent = models.ForeignKey(
        # Deleting a parent moves its subcategories to the top level.
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="children",
    )
    order = models.IntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return self.name

    def clean(self):
        """One level of nesting (the service checks the same)."""
        if self.parent_id is None:
            return
        if self.pk is not None and self.parent_id == self.pk:
            raise ValidationError({"parent": OWN_PARENT})
        if self.parent.parent_id is not None:
            raise ValidationError({"parent": ONE_LEVEL})
        if self.pk is not None and self.children.exists():
            raise ValidationError({"parent": HAS_CHILDREN})


class Product(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft"
        LIVE = "live"
        ARCHIVED = "archived"

    class Source(models.TextChoices):
        MANUAL = "manual"
        API = "api"
        SCRAPE = "scrape"

    name = models.CharField(max_length=NAME_MAX)
    slug = models.SlugField(max_length=80, unique=True)
    description = models.CharField(max_length=DESCRIPTION_MAX, blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True
    )
    categories = models.ManyToManyField(Category, blank=True, related_name="products")
    tags = models.JSONField(default=list, blank=True)
    seo_title = models.CharField(max_length=70, blank=True)
    seo_description = models.CharField(max_length=160, blank=True)
    option_names = models.JSONField(default=list, blank=True)  # at most MAX_OPTIONS
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.MANUAL)
    source_url = models.CharField(max_length=500, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # A JSON list of at most MAX_OPTIONS (the CASE keeps jsonb_array_length
            # away from non-arrays, where it would fail rather than refuse).
            models.CheckConstraint(
                condition=Case(
                    When(
                        Exact(JsonbTypeof("option_names"), "array"),
                        then=LessThanOrEqual(JsonbArrayLength("option_names"), MAX_OPTIONS),
                    ),
                    default=Value(False),
                    output_field=BooleanField(),
                ),
                name="shop_product_option_names_list_lte_3",
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if refusal := _text_list_refusal(self.option_names, MAX_OPTIONS):
            raise ValidationError({"option_names": refusal})


class Variant(models.Model):
    """One buyable version of a product: its option values (in the order of the
    product's option names), price, and stock."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    options = models.JSONField(default=list, blank=True)
    # NULL, not "": many variants have no SKU, and the unique constraint skips NULLs.
    sku = models.CharField(max_length=64, null=True, blank=True)  # noqa: DJ001
    price_minor = models.BigIntegerField()
    was_price_minor = models.BigIntegerField(null=True, blank=True)
    track_stock = models.BooleanField(default=True)
    stock = models.IntegerField(default=0)
    reserved = models.IntegerField(default=0)  # held by orders awaiting payment
    low_stock_line = models.IntegerField(null=True, blank=True)  # else the shop's default
    order = models.IntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["sku"], condition=Q(sku__isnull=False), name="shop_variant_sku_unique"
            ),
            models.UniqueConstraint(
                fields=["product", "options"], name="shop_variant_options_unique"
            ),
            models.CheckConstraint(condition=Q(stock__gte=0), name="shop_variant_stock_gte_0"),
            models.CheckConstraint(
                condition=Q(price_minor__gte=0), name="shop_variant_price_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(was_price_minor__isnull=True) | Q(was_price_minor__gte=0),
                name="shop_variant_was_price_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(reserved__gte=0), name="shop_variant_reserved_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(low_stock_line__isnull=True) | Q(low_stock_line__gte=0),
                name="shop_variant_low_stock_line_gte_0",
            ),
        ]

    def __str__(self):
        return " / ".join(map(str, self.options)) or f"variant {self.pk}"

    def clean(self):
        if refusal := _text_list_refusal(self.options, MAX_OPTIONS):
            raise ValidationError({"options": refusal})


class ProductPhoto(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="photos")
    media = models.ForeignKey("takeone_media.Media", on_delete=models.CASCADE, related_name="+")
    variant = models.ForeignKey(
        Variant, null=True, blank=True, on_delete=models.SET_NULL, related_name="photos"
    )
    order = models.IntegerField(default=0)
    alt = models.CharField(max_length=255, blank=True)
    # SHA-256 of the bytes as given (before cleaning): an import skips a photo the
    # product already has.
    source_hash = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return self.alt or f"photo {self.pk}"


class StockMovementQuerySet(models.QuerySet):
    """No bulk edits or removals of the stock log; only the shop's data deletion
    empties it (the manager's `purge_for_shop_data`)."""

    def update(self, **kwargs):
        raise TypeError(APPEND_ONLY)

    def bulk_update(self, objs, fields, batch_size=None):
        raise TypeError(APPEND_ONLY)

    def delete(self):
        raise TypeError(APPEND_ONLY)


class StockMovementManager(models.Manager.from_queryset(StockMovementQuerySet)):
    def purge_for_shop_data(self) -> int:
        """Delete every stock movement of this website: only for the module's "delete
        its data" action (catalog.delete_shop_data), before the variants go. On the
        manager only, so a filtered queryset can't look like it purges just its rows."""
        deleted, _ = models.QuerySet.delete(models.QuerySet(StockMovement, using=self.db))
        return deleted


class StockMovement(models.Model):
    """One stock change, never edited or removed. It keeps its variant from being
    deleted (a product with stock history is archived instead)."""

    class Reason(models.TextChoices):
        MANUAL = "manual"
        API = "api"
        CORRECTION = "correction"
        SALE = "sale"
        CANCELLED = "cancelled"  # put back by a cancelled order on delivery (orders.py)

    class ActorKind(models.TextChoices):  # capabilities.Actor.kind
        PERSON = "person"
        AI = "ai"
        KEY = "key"
        CHECKOUT = "checkout"  # a buyer's order (orders.py)

    variant = models.ForeignKey(Variant, on_delete=models.PROTECT, related_name="movements")
    change = models.IntegerField()
    stock_after = models.IntegerField()
    reason = models.CharField(max_length=12, choices=Reason.choices)
    actor_kind = models.CharField(max_length=10, choices=ActorKind.choices)
    actor_user_id = models.BigIntegerField(null=True, blank=True)  # no FK: sharding rule
    actor_key_id = models.BigIntegerField(null=True, blank=True)
    note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = StockMovementManager()

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.change:+d} ({self.reason})"

    def save(self, *args, **kwargs):
        """Insert only: a loaded row never saves again, and a new instance carrying an
        existing pk fails on the insert instead of overwriting that row."""
        if not self._state.adding:
            raise TypeError(APPEND_ONLY)
        kwargs["force_insert"] = True
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError(APPEND_ONLY)


class Order(models.Model):
    """A buyer's order: placed at the server's prices, holding its tracked stock while
    it awaits payment (orders.py). The reservation is held exactly while the status is
    `awaiting_payment`. The payment's own record is the payments module's; `token` is
    the reference it knows the order by.

    An order on delivery (`payment_method`) starts as `placed` with its stock sold, and
    `paid_at` alone says that the owner got the money: the status stays."""

    class Status(models.TextChoices):
        AWAITING_PAYMENT = "awaiting_payment"
        PLACED = "placed"  # on delivery: to send, not paid yet unless `paid_at` is set
        PAID = "paid"
        SENT = "sent"
        CANCELLED = "cancelled"
        EXPIRED = "expired"
        REFUNDED = "refunded"

    class PaymentMethod(models.TextChoices):
        ONLINE = "online"
        DELIVERY = "delivery"

    number = models.IntegerField(unique=True)
    token = models.CharField(max_length=32, unique=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.AWAITING_PAYMENT, db_index=True
    )
    payment_method = models.CharField(
        max_length=10,
        choices=PaymentMethod.choices,
        default=PaymentMethod.ONLINE,
        db_default=PaymentMethod.ONLINE,
    )
    refunded_minor = models.BigIntegerField(default=0)
    disputed = models.BooleanField(default=False)
    stock_short = models.BooleanField(default=False)  # paid after its stock went to others
    currency = models.CharField(max_length=3)
    total_minor = models.BigIntegerField()
    email = models.EmailField(max_length=254)
    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=40, blank=True)
    line1 = models.CharField(max_length=200)
    line2 = models.CharField(max_length=200, blank=True)
    city = models.CharField(max_length=100)
    postal_code = models.CharField(max_length=20, blank=True)
    region = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=2, validators=[RegexValidator(r"^[A-Z]{2}\Z")])
    note = models.CharField(max_length=500, blank=True)
    # What the buyer said at checkout of emails about similar offers (the box, ticked to
    # begin with); None for a checkout that didn't ask. Told to the client book with the
    # order's happenings (orders.py), with the website's language the buyer ordered in.
    emails_ok = models.BooleanField(null=True, blank=True)
    language = models.CharField(max_length=35, blank=True, default="", db_default="")
    payment_id = models.CharField(max_length=255, blank=True)
    payment_url = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.CheckConstraint(condition=Q(total_minor__gte=0), name="shop_order_total_gte_0"),
            models.CheckConstraint(
                condition=Q(refunded_minor__gte=0), name="shop_order_refunded_gte_0"
            ),
        ]

    def __str__(self):
        return f"order {self.number} ({self.status})"


class OrderLine(models.Model):
    """What was bought, as it was then: the product may change or go later, so its
    ids are plain ones."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    product_id = models.BigIntegerField()
    variant_id = models.BigIntegerField()
    name = models.CharField(max_length=NAME_MAX)
    options = models.JSONField(default=list, blank=True)
    sku = models.CharField(max_length=64, blank=True)
    unit_minor = models.BigIntegerField(validators=[MinValueValidator(0)])
    quantity = models.IntegerField(validators=[MinValueValidator(1)])
    # What this line holds in its variant's `reserved` while the order awaits payment:
    # its quantity when the variant tracked stock at checkout, else 0; back to 0 once
    # released or sold (whatever the variant's tracking is by then).
    reserved = models.IntegerField(default=0)
    # What this line of an order on delivery took from its variant's stock, for putting it
    # back when the order is cancelled (then 0); always 0 for an order paid online.
    taken = models.IntegerField(default=0, db_default=0)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(reserved__gte=0), name="shop_order_line_reserved_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(unit_minor__gte=0), name="shop_order_line_unit_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1), name="shop_order_line_quantity_gte_1"
            ),
        ]

    def __str__(self):
        return f"{self.quantity} x {self.name}"


class Wish(models.Model):
    """A product a signed-in visitor of the website wished (wishlist.py). The visitor is a
    plain id of the visitors module's (the sharding rule); the wish goes with the product."""

    visitor_id = models.PositiveBigIntegerField(db_index=True)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="wishes")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["visitor_id", "product"], name="shop_wish_unique"),
        ]

    def __str__(self):
        return f"visitor {self.visitor_id} wishes {self.product_id}"


class OrderNumber(models.Model):
    """One row, locked while an order takes the next number (orders.py): two orders
    placed at once never get the same one."""

    def __str__(self):
        return "order numbers"
