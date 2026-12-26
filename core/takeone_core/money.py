"""Money: whole minor units (cents) in one currency, never floats. The one reader and the
one writer of a price, for every module and for the platform's spreadsheet import.

- `parse_amount` reads what people type in the common European and English notations
  (`12,50`, `1 234,56`, `1.234,56`, `1,234.56`), with the currency's own symbol or code.
  A single separator followed by exactly three digits (`1.234`) could be either a
  thousands or a decimal separator, so it is refused (`AmountError.unclear`) unless the
  caller says which mark is the decimal one.
- `decimal_mark` says which mark a whole column of a sheet uses, from its cells.
- `read_cell` reads one cell of a sheet, given that mark.
- `format_amount` writes an amount."""

import re
import unicodedata
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

Mark = Literal[".", ","]  # a decimal separator

# ISO 4217 code -> minor-unit exponent. No three-decimal currencies: their amounts
# (`1.234`) would read as ambiguous, and `decimal_mark` takes three digits for thousands.
CURRENCIES: dict[str, int] = {
    "EUR": 2,
    "USD": 2,
    "GBP": 2,
    "BGN": 2,
    "RON": 2,
    "PLN": 2,
    "CZK": 2,
    "HUF": 2,
    "SEK": 2,
    "DKK": 2,
    "NOK": 2,
    "CHF": 2,
    "TRY": 2,
    "JPY": 0,
}
NAMES = {
    "EUR": "Euro",
    "USD": "US dollar",
    "GBP": "Pound sterling",
    "BGN": "Bulgarian lev",
    "RON": "Romanian leu",
    "PLN": "Polish złoty",
    "CZK": "Czech koruna",
    "HUF": "Hungarian forint",
    "SEK": "Swedish krona",
    "DKK": "Danish krone",
    "NOK": "Norwegian krone",
    "CHF": "Swiss franc",
    "TRY": "Turkish lira",
    "JPY": "Japanese yen",
}
SYMBOLS: dict[str, tuple[str, ...]] = {
    "EUR": ("€",),
    "USD": ("US$", "$"),
    "GBP": ("£",),
    "BGN": ("лв.", "лв"),
    "RON": ("lei",),
    "PLN": ("zł",),
    "CZK": ("Kč",),
    "HUF": ("Ft",),
    "SEK": ("kr",),
    "DKK": ("kr.", "kr"),
    "NOK": ("kr",),
    "CHF": ("Fr.",),
    "TRY": ("₺",),
    "JPY": ("¥", "円"),
}
MAX_MINOR = 10**15  # far above any price, far below BigInt's end
MAX_DIGITS = 16  # whole-unit digits worth reading at all

NOT_AN_AMOUNT = "Enter an amount like 12.50."
NEGATIVE = "An amount can't be negative."
AMBIGUOUS = "Is {text} a thousand or a decimal? Write it like 1234 or 1.234,00."
TOO_MANY_DECIMALS = "{currency} amounts have at most {exponent} decimals."
NO_DECIMALS = "{currency} amounts have no decimals."
TOO_LARGE = "That amount is too large."

_GROUPING = "   '’"  # spaces (also no-break ones) and apostrophes: thousands
_SHAPE = re.compile(r"[0-9][0-9.,]*")


UNCLEAR_CELL = "Its point or comma could be for thousands or for decimals."

# What may stand beside a price's number in a sheet: a currency's sign, code or usual short
# name, any currency's. Any other word ("from", "per kg") changes what the number means.
CURRENCY_WORDS = frozenset(
    "aed ars aud bam bgn brl cad chf clp cny cop czk dkk egp eur gbp gel hkd hrk huf idr ils "
    "inr isk jpy kes krw kzt lei lev leva mad mdl mkd mxn myr ngn nok nzd pen php pkr pln qar "
    "ron rsd rub sar sek sgd thb try tnd twd uah usd uyu vnd zar "
    "euro euros dollar dollars pound pounds kr kč kc zł zl zlotych ft din rs tl r fr sfr "
    "евро лв лева лев руб р грн дин ден ευρώ".split()
)
_DOLLARS = re.compile(r"\b(us|ca|au|nz|hk|mx|a|c|s|r)\s?\$", re.I)  # US$, A$, R$
_CELL_NUMBER = re.compile(r"\d[\d\s'’,.]*")  # \s: no-break and thin spaces too
_WORD = re.compile(r"[^\W\d_]+")


class AmountError(ValueError):
    """The text isn't an amount; `message` is safe to show to whoever typed it.
    `unclear`: it would be one, but its only separator could group thousands or start the
    decimals."""

    def __init__(self, message: str, *, unclear: bool = False):
        super().__init__(message)
        self.message = message
        self.unclear = unclear


def _strip_currency(text: str, currency: str) -> str:
    marks = sorted((*SYMBOLS.get(currency, ()), currency), key=len, reverse=True)
    lowered = text.lower()
    for mark in marks:
        mark = mark.lower()
        if lowered.startswith(mark):
            return text[len(mark) :].strip()
        if lowered.endswith(mark):
            return text[: -len(mark)].strip()
    return text


def _groups_ok(integer: str, separators: str) -> bool:
    """`integer` is digits split by `separators` into groups of three (the first 1-3)."""
    groups = re.split(f"[{re.escape(separators)}]", integer)
    return (
        all(g.isdigit() for g in groups)
        and 1 <= len(groups[0]) <= 3
        and all(len(g) == 3 for g in groups[1:])
    )


def _other(mark: Mark) -> Mark:
    return "," if mark == "." else "."


def _shown(number: str) -> tuple[Mark | None, bool]:
    """The decimal mark `number` shows by itself (None: it has no separator), and whether
    that is unclear: one separator, then exactly three digits. (After more than three
    digits or a leading 0 it can't group thousands: `1234,500`, `0,500`.)"""
    dots, commas = number.count("."), number.count(",")
    if dots and commas:  # the last one is the decimal separator
        return ("." if number.rfind(".") > number.rfind(",") else ","), False
    if not dots and not commas:
        return None, False
    mark: Mark = "." if dots else ","
    if dots + commas > 1:  # one kind, repeated: thousands
        return _other(mark), False
    whole, _, rest = number.partition(mark)
    return mark, len(rest) == 3 and len(whole) <= 3 and not whole.startswith("0")


def _split(number: str, mark: Mark | None) -> tuple[str, str]:
    """The whole digits and the decimals of `number` (digits, points and commas), where
    `mark` is the decimal separator and the other one groups thousands. None: the number
    has no separator."""
    whole, found, fraction = number.partition(mark) if mark else (number, "", "")
    if found and not fraction.isdecimal():  # empty, or a second separator
        raise AmountError(NOT_AN_AMOUNT)
    if not whole.isdecimal() and not _groups_ok(whole, ".,"):
        raise AmountError(NOT_AN_AMOUNT)
    if not found and re.fullmatch(r"0[0-9]*[.,][0-9]{3}", whole):  # 0,500 is never thousands
        raise AmountError(NOT_AN_AMOUNT)
    return whole.replace(".", "").replace(",", ""), fraction


def _minor(whole: str, fraction: str, currency: str) -> int:
    exponent = CURRENCIES[currency]
    if len(fraction) > exponent:
        if exponent == 0:
            raise AmountError(NO_DECIMALS.format(currency=currency))
        raise AmountError(TOO_MANY_DECIMALS.format(currency=currency, exponent=exponent))
    digits = whole.lstrip("0") or "0"
    if len(digits) > MAX_DIGITS:  # before int(): Python refuses over 4300 digits
        raise AmountError(TOO_LARGE)
    minor = int(digits) * 10**exponent + int(fraction.ljust(exponent, "0") or 0)
    if minor > MAX_MINOR:
        raise AmountError(TOO_LARGE)
    return minor


def parse_amount(text: str, currency: str, mark: Mark | None = None) -> int:
    """The amount in `text` as minor units of `currency`; AmountError if it isn't one.
    `mark` says which separator is the decimal one: then nothing is unclear, and an
    amount written the other way is refused."""
    cleaned = _strip_currency(text.strip(), currency)
    if cleaned.startswith("-"):
        raise AmountError(NEGATIVE)
    spaced = cleaned.strip(_GROUPING)
    grouped_by_space = any(c in _GROUPING for c in spaced)
    if grouped_by_space and not _groups_ok(spaced.split(",")[0].split(".")[0], _GROUPING):
        raise AmountError(NOT_AN_AMOUNT)
    number = "".join(c for c in spaced if c not in _GROUPING)
    if not _SHAPE.fullmatch(number):
        raise AmountError(NOT_AN_AMOUNT)
    if mark is None:
        # Whoever typed it can be asked, so 0.500 and 1234.500 are refused as well.
        if re.fullmatch(r"[0-9]+[.,][0-9]{3}", number):
            raise AmountError(AMBIGUOUS.format(text=text.strip()), unclear=True)
        mark, _ = _shown(number)
    whole, fraction = _split(number, mark)
    return _minor(whole, fraction, currency)


def _cell_number(text: str) -> str:
    """The number in a sheet's price cell, as ASCII digits, points and commas; AmountError
    when the cell holds anything else but a currency's sign, code or name."""
    text = _DOLLARS.sub("$", text)
    found = _CELL_NUMBER.search(text)
    if found is None:
        raise AmountError(NOT_AN_AMOUNT)
    beside = _WORD.sub(
        lambda m: "" if m.group().lower() in CURRENCY_WORDS else "?",
        text[: found.start()] + " " + text[found.end() :],
    )
    if not all(c in ". " or c.isspace() or unicodedata.category(c) == "Sc" for c in beside):
        raise AmountError(NEGATIVE if text.strip().startswith("-") else NOT_AN_AMOUNT)
    return _joined(found.group())


def _joined(text: str) -> str:
    """A run of digits, separators, spaces and apostrophes as one number."""
    number = re.sub(r"[\s'’]+", " ", text).rstrip(" ,.")
    number = re.sub(r" ?([.,]) ?", r"\1", number)
    if " " in number:  # spaces and apostrophes group thousands, before any other separator
        whole = re.split("[.,]", number, maxsplit=1)[0]
        if " " in number[len(whole) :] or not _groups_ok(whole, " "):
            raise AmountError(NOT_AN_AMOUNT)
        number = number.replace(" ", "")
    return "".join(c if c in ".," else str(unicodedata.decimal(c)) for c in number)


def read_cell(cell: object, currency: str, mark: Mark | None = None) -> int:
    """The price in a sheet's cell as minor units of `currency`; AmountError if it isn't
    one. `mark` is the column's decimal mark (`decimal_mark`); without it an unclear cell
    is refused. No message quotes the cell.

    A number is rounded half up to the currency's decimals. Text may have any currency's
    sign, code or name beside it, and is never rounded: decimals past the currency's must
    be zeros (`0,500` is 0.50)."""
    if isinstance(cell, int | float) and not isinstance(cell, bool):
        return _number_cell(cell, currency)
    if not isinstance(cell, str):
        raise AmountError(NOT_AN_AMOUNT)
    number = _cell_number(cell)
    if mark is None:
        mark, unclear = _shown(number)
        if unclear:
            raise AmountError(UNCLEAR_CELL, unclear=True)
    whole, fraction = _split(number, mark)
    exponent = CURRENCIES[currency]
    if not fraction[exponent:].strip("0"):
        fraction = fraction[:exponent]
    return _minor(whole, fraction, currency)


def _number_cell(cell: int | float, currency: str) -> int:
    amount = Decimal(str(cell)) if isinstance(cell, float) else Decimal(cell)
    if not amount.is_finite():
        raise AmountError(NOT_AN_AMOUNT)
    if amount < 0:
        raise AmountError(NEGATIVE)
    amount *= 10 ** CURRENCIES[currency]
    if amount > MAX_MINOR:
        raise AmountError(TOO_LARGE)
    return int(amount.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _seen(number: str) -> tuple[Mark | None, bool]:
    """`_shown`, for a number that can be read; AmountError for any other."""
    mark, unclear = _shown(number)
    _split(number, mark)
    return mark, unclear


def _shown_inside(cell: str) -> set[Mark]:
    """The marks clearly shown by the numbers in a cell that is refused as a price
    (`12,50 per kg`, `-12,50`, `12,50-15,00`)."""
    marks: set[Mark] = set()
    for found in _CELL_NUMBER.finditer(cell):
        try:
            numbers = [_joined(found.group())]
        except AmountError:  # several, with spaces between them
            numbers = found.group().split()
        for number in numbers:
            try:
                mark, unclear = _seen(_joined(number))
            except AmountError:
                continue
            if mark and not unclear:
                marks.add(mark)
    return marks


def decimal_mark(cells: Iterable[object], currency: str) -> Mark | None:
    """The decimal mark a whole column of prices shows, for `read_cell`. None: nothing
    shows one, or the column contradicts itself, and `read_cell` refuses its unclear cells.

    Numbers count for nothing. A cell shows its mark when it has both separators, one that
    isn't followed by exactly three digits, or several of one kind. One followed by three
    digits is unclear, unless what is before it can't be a group of thousands (`1234,500`,
    `0,500`): then it shows its mark. A cell that is refused as a price (`12,50 per kg`)
    counts only for the marks its numbers clearly show. When nothing shows the mark, unclear
    cells group thousands: no currency here has three decimals."""
    if currency not in CURRENCIES:
        raise KeyError(currency)
    marks: set[Mark] = set()
    for cell in cells:
        if not isinstance(cell, str):
            continue
        try:
            mark, unclear = _seen(_cell_number(cell))
        except AmountError:
            marks |= _shown_inside(cell)
            continue
        if mark is not None:
            marks.add(_other(mark) if unclear else mark)
    return marks.pop() if len(marks) == 1 else None


def format_amount(minor: int, currency: str) -> str:
    """`minor` units of `currency` as a plain decimal (`12.50`), which `parse_amount`
    reads back."""
    exponent = CURRENCIES[currency]
    sign = "-" if minor < 0 else ""
    whole, part = divmod(abs(minor), 10**exponent)
    if exponent == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{part:0{exponent}d}"
