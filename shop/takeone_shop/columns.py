"""The template's columns (plan D14) and one row of them made into product values: the
scrape's rows (scrape/feeds.py, scrape/schema_org.py) and the export's columns.

A row is {template column: text}. `normalise` reads its texts into values (prices as
minor units, lists split on `|`, yes/no, counts, photos as links) and lists what is
wrong with it as `RowProblem`s, each with a fixed English message. A blank cell means
"not given".
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from takeone_core.money import AmountError, parse_amount
from takeone_core.text import is_one_line

from .catalog import SLUG_PATTERN
from .limits import DESCRIPTION_MAX, MAX_OPTIONS, NAME_MAX
from .slugs import slugify
from .stock import MAX_STOCK

TEMPLATE_COLUMNS = (
    "product_slug",
    "name",
    "description",
    "status",
    "categories",
    "tags",
    "seo_title",
    "seo_description",
    "option1_name",
    "option1_value",
    "option2_name",
    "option2_value",
    "option3_name",
    "option3_value",
    "sku",
    "price",
    "was_price",
    "track_stock",
    "stock",
    "low_stock",
    "photos",
)
LIST_SEPARATOR = "|"
CATEGORY_SEPARATOR = ">"

# Problem codes, each with its fixed message.
NO_PRICE = "NO_PRICE"
PRICE_NOT_A_NUMBER = "PRICE_NOT_A_NUMBER"
NO_NAME = "NO_NAME"
NAME_TOO_LONG = "NAME_TOO_LONG"
DESCRIPTION_TOO_LONG = "DESCRIPTION_TOO_LONG"
INVALID_VALUE = "INVALID_VALUE"  # a count, a yes/no, a SKU or a text over its length

MESSAGES = {
    NO_PRICE: "This row has no price.",
    PRICE_NOT_A_NUMBER: "This row's price isn't an amount we can read. Write it like 12.50.",
    NO_NAME: "This row has no name.",
    NAME_TOO_LONG: f"This row's name is over {NAME_MAX} characters.",
    DESCRIPTION_TOO_LONG: f"This row's description is over {DESCRIPTION_MAX:,} characters.",
    INVALID_VALUE: (
        "This row has a value we can't use: a count, a yes/no, a SKU, or a text that is too long."
    ),
}

# Lengths the catalogue takes (catalog.py's input models).
TAG_MAX, TAGS_MAX = 40, 20
OPTION_NAME_MAX, OPTION_VALUE_MAX = 40, 100
SKU_MAX = 64
SEO_TITLE_MAX, SEO_DESCRIPTION_MAX = 70, 160
CATEGORY_NAME_MAX = 100
SLUG_MAX = 80

_ESCAPED = re.compile(r"^'(?=[=+\-@\t\r])")  # the export's formula escaping (Task 15)
_LINK = ("http://", "https://")
_YES = {"true", "yes", "y", "1", "on"}
_NO = {"false", "no", "n", "0", "off"}


@dataclass(frozen=True)
class RowProblem:
    code: str
    message: str

    def as_dict(self) -> dict:
        return asdict(self)


def problem(code: str, message: str | None = None) -> RowProblem:
    return RowProblem(code, message if message is not None else MESSAGES[code])


def unescape(text: str) -> str:
    """Drop one leading `'` the export put before `=`, `+`, `-`, `@`, tab or CR."""
    return _ESCAPED.sub("", text, count=1)


def _split(text: str) -> list[str]:
    return [part.strip() for part in text.split(LIST_SEPARATOR) if part.strip()]


def _count(text: str) -> int | None:
    text = text.strip()
    if re.fullmatch(r"\d{1,7}(?:\.0+)?", text):  # "12", and "12.0" from a spreadsheet
        number = int(text.split(".")[0])
        return number if number <= MAX_STOCK else None
    return None


def normalise(row: dict[str, str], currency: str) -> tuple[dict, list[RowProblem]]:
    """The row's values, for the columns it gives, and its problems."""
    cells = {
        column: unescape(str(value)).strip()
        for column, value in row.items()
        if column in TEMPLATE_COLUMNS and value is not None
    }
    given = {column: value for column, value in cells.items() if value}
    data: dict = {}
    codes: list[str] = []

    def bad(code: str) -> None:
        if code not in codes:
            codes.append(code)

    if "product_slug" in given:
        slug = given["product_slug"].lower()
        if not (re.fullmatch(SLUG_PATTERN, slug) and len(slug) <= SLUG_MAX):
            slug = slugify(slug)
        if slug:
            data["product_slug"] = slug
    if "name" in given:
        data["name"] = given["name"]
        if len(given["name"]) > NAME_MAX:
            bad(NAME_TOO_LONG)
    else:
        bad(NO_NAME)
    if "description" in given:
        data["description"] = given["description"]
        if len(given["description"]) > DESCRIPTION_MAX:
            bad(DESCRIPTION_TOO_LONG)
    if "categories" in given:
        paths = []
        for part in _split(given["categories"]):
            names = [n.strip() for n in part.split(CATEGORY_SEPARATOR) if n.strip()]
            if not 1 <= len(names) <= 2 or any(len(n) > CATEGORY_NAME_MAX for n in names):
                bad(INVALID_VALUE)
                continue
            if names not in paths:
                paths.append(names)
        data["categories"] = paths
    if "tags" in given:
        tags = list(dict.fromkeys(_split(given["tags"])))
        if len(tags) > TAGS_MAX or any(len(t) > TAG_MAX for t in tags):
            bad(INVALID_VALUE)
        data["tags"] = tags
    for column, most in (("seo_title", SEO_TITLE_MAX), ("seo_description", SEO_DESCRIPTION_MAX)):
        if column in given:
            data[column] = given[column]
            if len(given[column]) > most:
                bad(INVALID_VALUE)
    options = []
    for n in range(1, MAX_OPTIONS + 1):
        name, value = given.get(f"option{n}_name"), given.get(f"option{n}_value")
        if name is None and value is None:
            continue
        if name is None or value is None:
            bad(INVALID_VALUE)
            continue
        if len(name) > OPTION_NAME_MAX or len(value) > OPTION_VALUE_MAX:
            bad(INVALID_VALUE)
        options.append([name, value])
    if options:
        data["options"] = options
    if "sku" in given:
        data["sku"] = given["sku"]
        if len(given["sku"]) > SKU_MAX or not is_one_line(given["sku"]):
            bad(INVALID_VALUE)
    for column, key in (("price", "price_minor"), ("was_price", "was_price_minor")):
        if column in given:
            try:
                data[key] = parse_amount(given[column], currency)
            except AmountError:
                bad(PRICE_NOT_A_NUMBER)
    if "price" not in given:
        bad(NO_PRICE)
    if "track_stock" in given:
        answer = given["track_stock"].casefold()
        if answer in _YES or answer in _NO:
            data["track_stock"] = answer in _YES
        else:
            bad(INVALID_VALUE)
    for column, key in (("stock", "stock"), ("low_stock", "low_stock_line")):
        if column in given:
            number = _count(given[column])
            if number is None:
                bad(INVALID_VALUE)
            else:
                data[key] = number
    if "photos" in given:  # links only: a scraped page's photos
        links = [p for p in _split(given["photos"]) if p.lower().startswith(_LINK)]
        data["photos"] = list(dict.fromkeys(links))
    return data, [problem(code) for code in codes]
