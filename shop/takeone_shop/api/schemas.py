"""What the shop's door for the website's visitors takes and answers at the checkout and
for the wishlist. The products it shows are `public.py`'s, and what the owner manages is
described in content/."""

from typing import Annotated, Literal

from django_countries import countries
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
)
from takeone_core.rows import MAX_ID
from takeone_core.text import LANGUAGE_TAG_MAX, NOTE, ONE_LINE, language_tag

from ..catalog import SLUG_PATTERN
from ..limits import MAX_WISHES
from ..orders import MAX_LINES, MAX_QUANTITY, Buyer


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- The checkout (the site's door) ------------------------------------------------

EMAIL_MAX = 254  # Order.email
LANGUAGE_MAX = LANGUAGE_TAG_MAX  # Order.language holds as much


def _text(max_length: int, *, required: bool = True, pattern: str = ONE_LINE):
    """Buyer text, on one line of the owner's email; only the note may run over lines."""
    return Annotated[
        str,
        Field(strict=True),
        StringConstraints(
            strip_whitespace=True,
            min_length=1 if required else 0,
            max_length=max_length,
            pattern=pattern,
        ),
    ]


class CheckoutLineIn(_In):
    variant_id: Annotated[int, Field(strict=True, ge=1, le=MAX_ID)]
    quantity: Annotated[int, Field(strict=True, ge=1, le=MAX_QUANTITY)]


class AddressIn(_In):
    """Where the order goes; the country is an ISO 3166 two-letter code (any case)."""

    line1: _text(200)
    line2: _text(200, required=False) = ""
    city: _text(100)
    postal_code: _text(20, required=False)
    region: _text(100, required=False) = ""
    country: _text(2)

    @field_validator("country")
    @classmethod
    def _iso(cls, country: str) -> str:
        if country.upper() not in countries:
            raise ValueError("not a country code")
        return country.upper()


class CheckoutIn(_In):
    """A guest's order: the cart's lines (variant ids and quantities only: the prices
    are the server's), the buyer's contact and delivery address, a note, how they pay (a
    website built before there was a choice leaves it out), whether we may email them about
    similar offers (`emails_ok`, the box; a website built before it leaves it out), the
    website's language of the page (`language`: a language tag, kept as its lower-case primary
    language, "bg" of "bg-BG", or ""; anything else is refused), and
    `website` (the honeypot: a person leaves it empty)."""

    lines: Annotated[list[CheckoutLineIn], Field(min_length=1, max_length=MAX_LINES)]
    email: EmailStr
    name: _text(200)
    phone: _text(40, required=False) = ""
    address: AddressIn
    note: _text(500, required=False, pattern=NOTE) = ""
    payment: Literal["online", "delivery"] | None = None
    emails_ok: Annotated[bool, Field(strict=True)] | None = None
    language: _text(LANGUAGE_MAX, required=False) = ""
    website: Annotated[str, StringConstraints(max_length=200)] = ""

    @field_validator("email")
    @classmethod
    def _short_enough(cls, email: str) -> str:
        if len(email) > EMAIL_MAX:
            raise ValueError("too long")
        return email

    @field_validator("language")
    @classmethod
    def _a_language(cls, language: str) -> str:
        tag = language_tag(language)
        if language and not tag:
            raise ValueError("not a language tag")
        return tag

    def buyer(self) -> Buyer:
        return Buyer(
            email=self.email,
            name=self.name,
            phone=self.phone,
            line1=self.address.line1,
            line2=self.address.line2,
            city=self.address.city,
            postal_code=self.address.postal_code,
            region=self.address.region,
            country=self.address.country,
            note=self.note,
            emails_ok=self.emails_ok,
            language=self.language,
        )


# --- The wishlist (the site's door) -------------------------------------------------

PRODUCT_SLUG_MAX = 80  # Product.slug
ProductSlug = Annotated[
    str, Field(strict=True), StringConstraints(max_length=PRODUCT_SLUG_MAX, pattern=SLUG_PATTERN)
]


class WishesIn(_In):
    """Products to wish, by their addresses: the browser's list at sign-in, or one heart."""

    products: Annotated[list[ProductSlug], Field(max_length=MAX_WISHES)]


class OrderLineStatusOut(BaseModel):
    name: str
    options: list[str]
    quantity: int
    unit_minor: int


class OrderStatusOut(BaseModel):
    """What the thank-you page shows of an order: never the buyer's contact or address."""

    number: int
    status: str
    payment_method: str
    paid: bool
    currency: str
    total_minor: int
    lines: list[OrderLineStatusOut]
