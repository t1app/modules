"""What is sent for an item, checked against its content type before the module sees it
(takeone_core.contracts.content says what the values are). The check is shallow: unknown
keys, what this member may set, kinds, required, lengths, how many, choices. Every rule of
the business is the module's, and so is what only the item as it is now can tell: how many
rows or photos it has after a change, how many options a row needs, whether an id is there.

Everything that is wrong is refused at once, each at its place. What the module gets has
plain values: a price as `24.00` in the item's currency, every date in ISO 8601, `""` or null
where nothing was given. A new item, and a new row, has every field that may be set: what
wasn't sent has its default. What a member may not set has its default as well."""

import functools
import re
from collections.abc import Callable, Container
from datetime import UTC, date, datetime
from typing import Any

from takeone_core.capabilities import Actor
from takeone_core.contracts.content import ITEM_ID, NEW_ROW, Action, ContentType, Field
from takeone_core.contracts.content import READ_ONLY as READ_KINDS
from takeone_core.media.images import KEY_RE as MEDIA_KEY
from takeone_core.money import CURRENCIES, NOT_AN_AMOUNT, AmountError, format_amount, parse_amount
from takeone_core.refusals import Refused
from takeone_core.text import NOTE, is_one_line

NOT_SAVED = "Not saved. See what's marked."
UNKNOWN = "There's no such field."
READ_ONLY = "This can't be changed."
FIXED = "This can't be changed any more."
NOT_ALLOWED = "You don't have permission to change this."
NOT_ALLOWED_TO_ADD = (
    "You can't add this: it needs {a_label}, which you don't have permission to set."
)
MISSING = "Give the {one} {a_label}."
NOT_TEXT = "Write a text."
NOT_ONE_LINE = "Write this on one line."
EMPTY_TEXT = "One of these is empty."
BAD_CHARACTERS = "This has characters that can't be saved."
TOO_LONG = "Use at most {max} characters."
NOT_A_NUMBER = "Write a whole number."
TOO_SMALL = "Use at least {min}."
TOO_LARGE = "Use at most {max}."
NOT_MONEY = "Write the {label} as a number, like {example}."
UNCLEAR_MONEY = "Is that thousands or decimals? Write the {label} like {example}."
NOT_YES_OR_NO = "Choose yes or no."
NOT_A_CHOICE = "Choose one of the options."
NOT_A_DATE = "Write the date like 2026-12-24."
NOT_A_TIME = "Write the date and time like 2026-12-24T09:30:00+00:00."
NOT_A_LIST = "This must be a list."
NOT_A_CHANGE = "Send what changes, under: {keys}."
TOO_FEW = "Add at least {min}."
TOO_MANY = "At most {max}."
TWICE = "The same one is there twice."
NO_COLUMNS = "Say in `columns` which names the options are written for."
NOT_AN_ID = "This isn't an id."
NEW_ROW_ID = f"Give each new one an id that starts with {NEW_ROW}"
NOT_A_PHOTO = "This isn't a photo's key."
NO_CAPTION = "Here a photo has no text of its own."
NO_SUCH_ROW = "This photo belongs to a row that isn't there."

NUMBER_MAX = 2**31 - 1  # without a `max`: what a database's plain integer holds
MONEY_MAX = 40  # characters of a price worth reading
TAG_MAX = 255  # characters of a tag, a row's option, a photo's description
TAGS_MAX = 100  # where the field sets no limit, as below
LIST_MAX = 1000  # rows, photos and related items
PLACES_MAX = 100  # how many places a refusal names

_NOTE = re.compile(NOTE)
_SURROGATE = re.compile("[\ud800-\udfff]")  # half a character: no database takes it
_SENT_KEY = re.compile(r"[a-z][a-z0-9_]{0,40}")  # an unknown key that may be named
NO_KEYS: frozenset[str] = frozenset()
_PHOTO_KEYS = frozenset({"media", "url", "alt", "for"})

_WRONG = object()  # in place of a value that was refused


def added(actor: Actor, each: ContentType, seen: Container[str], sent: dict) -> dict:
    """The values of a new item. `seen`: the content types of the module that `actor` may
    view; a field that leads to another one is not theirs to set."""
    check = _Check(actor, each, seen, sent, each.currency, adding=True)
    return check.done(check.new(each.fields, sent, "", each.one))


def changed(
    actor: Actor, each: ContentType, seen: Container[str], sent: dict, currency: Callable[[], str]
) -> dict:
    """The changes to an item, whose `currency` is asked only when a price is among them."""
    check = _Check(actor, each, seen, sent, currency, adding=False)
    return check.done(check.changes(each.fields, sent, "", each.one))


def inputs(actor: Actor, each: ContentType, action: Action, sent: dict) -> dict:
    """What an action asks for, as an added item's values: every input, what wasn't sent with
    its default; a key that is no input is refused. Its kinds need no currency."""
    check = _Check(actor, each, (), sent, None, adding=True)
    return check.done(check.new(action.inputs, sent, "", each.one))


def may_set(
    actor: Actor, each: ContentType, seen: Container[str], sent: dict, *, adding: bool
) -> None:
    """Refuse what `actor` may not set among the fields that were sent, and look at nothing
    else: the check for a repeated request, whose values were checked the first time."""
    check = _Check(actor, each, seen, sent, None, adding=adding)
    check.rights(each.fields, sent, "")
    check.done({})


def _named(label: str) -> str:
    """A label inside a sentence: "Price" is "price", "SKU" stays."""
    return label if label[:2].isupper() else label[:1].lower() + label[1:]


def _a(label: str) -> str:
    named = _named(label)
    return f"{'an' if named[:1].lower() in tuple('aeiou') else 'a'} {named}"


def _nothing(value: Any) -> bool:
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def _listed(value: Any) -> Any:
    return list(value) if isinstance(value, tuple) else value


def _is_id(value: Any) -> bool:
    return isinstance(value, str) and ITEM_ID.fullmatch(value) is not None


def _new_rows(sent: Any) -> frozenset[str]:
    """The temporary ids of the new rows in a rows field, as it was sent."""
    rows = sent.get("set") if isinstance(sent, dict) else sent
    if not isinstance(rows, list):
        return frozenset()
    ids = (row.get("id") for row in rows if isinstance(row, dict))
    return frozenset(i for i in ids if isinstance(i, str) and i.startswith(NEW_ROW))


class _Check:
    """One item that was sent, new (`adding`) or changed. A place is written as the refusal
    has it; `at` is what stands before a cell's key ("parts.2.")."""

    def __init__(self, actor, each, seen, sent, currency, *, adding: bool):
        self.actor = actor
        self.each = each
        self.seen = seen
        self.sent = sent
        self.currency = functools.cache(currency) if currency else None
        self.adding = adding
        self.words = ""  # a refusal that has no place
        self.places: dict[str, str] = {}

    def done(self, values: dict) -> dict:
        if self.words or self.places:
            raise Refused("invalid", self.words or NOT_SAVED, self.places)
        return values

    def wrong(self, place: str, message: str, **parts: object) -> Any:
        if len(self.places) < PLACES_MAX:
            self.places.setdefault(place, message.format(**parts))
        return _WRONG

    def missing(self, field: Field, place: str, one: str) -> Any:
        if field.many or field.kind in ("tags", "photos", "rows"):
            return self.wrong(place, TOO_FEW, min=field.min_items or 1)
        return self.wrong(place, MISSING, one=one, a_label=_a(field.label))

    # --- the fields of an item, or of a row ---------------------------------------------------

    def refused(self, field: Field, *, new: bool) -> str:
        """Why this member may not set the field; "" when they may."""
        if field.read_only or field.kind in READ_KINDS:
            return READ_ONLY
        if field.capability and field.capability not in self.actor.capabilities:
            return NOT_ALLOWED
        if field.to and field.to not in self.seen:
            return NOT_ALLOWED
        return FIXED if field.fixed and not new else ""

    def rights(self, fields: tuple[Field, ...], sent: dict, at: str) -> None:
        for field in fields:
            if field.key not in sent:
                continue
            value = sent[field.key]
            if self.refused(field, new=True) == NOT_ALLOWED:
                self.wrong(at + field.key, NOT_ALLOWED)
            elif field.kind == "rows":
                rows = value.get("set") if isinstance(value, dict) else value
                for n, row in enumerate(rows if isinstance(rows, list) else ()):
                    if isinstance(row, dict):
                        self.rights(field.fields, row, f"{at}{field.key}.{n}.")

    def known(self, fields: tuple[Field, ...], sent: dict, at: str, also: frozenset) -> None:
        for key in sorted(sent.keys() - {field.key for field in fields} - also):
            if _SENT_KEY.fullmatch(key):
                self.wrong(at + key, UNKNOWN)
            else:  # what was sent isn't repeated, unless it could be a field's key
                self.words = UNKNOWN

    def new(
        self, fields: tuple[Field, ...], sent: dict, at: str, one: str, also: frozenset = NO_KEYS
    ) -> dict:
        """Every field but the read-only ones: what was sent, or the default."""
        self.known(fields, sent, at, also)
        values = {}
        for field in fields:
            place = at + field.key
            why = self.refused(field, new=True)
            if field.key in sent:
                values[field.key] = (
                    self.wrong(place, why)
                    if why
                    else self.value(field, sent[field.key], place, one, new=True)
                )
            elif why != READ_ONLY:
                value = _listed(field.empty if field.default is None else field.default)
                values[field.key] = value
                if _nothing(value) and (field.required or field.min_items):
                    if why:
                        self.words = NOT_ALLOWED_TO_ADD.format(a_label=_a(field.label))
                    else:
                        self.missing(field, place, one)
        return values

    def changes(
        self, fields: tuple[Field, ...], sent: dict, at: str, one: str, also: frozenset = NO_KEYS
    ) -> dict:
        """Only what was sent."""
        self.known(fields, sent, at, also)
        values = {}
        for field in fields:
            if field.key in sent:
                place = at + field.key
                why = self.refused(field, new=False)
                values[field.key] = (
                    self.wrong(place, why)
                    if why
                    else self.value(field, sent[field.key], place, one, new=False)
                )
        return values

    # --- one value ----------------------------------------------------------------------------

    def value(self, field: Field, value: Any, place: str, one: str, *, new: bool) -> Any:
        in_parts = field.kind in ("rows", "photos") and not self.adding
        if _nothing(value) and not in_parts and (field.kind != "bool" or value is None):
            if field.required or field.min_items:
                return self.missing(field, place, one)
            return _listed(field.empty)
        match field.kind:
            case "text" | "long":
                longest = field.max_length
                return self.text(value, place, longest, one_line=field.kind == "text")
            case "number":
                if field.counted and not new and isinstance(value, dict):
                    return self.counted(field, value, place)
                return self.number(field, value, place)
            case "money":
                return self.money(field, value, place)
            case "bool":
                return value if isinstance(value, bool) else self.wrong(place, NOT_YES_OR_NO)
            case "choice":
                fits = value in [choice.value for choice in field.choices]
                return value if fits else self.wrong(place, NOT_A_CHOICE)
            case "date":
                return self.date(value, place)
            case "datetime":
                return self.datetime(value, place)
            case "tags":
                return self.tags(value, place, field.max_items)
            case "related":
                return self.related(field, value, place)
            case "rows":
                return self.rows(field, value, place)
            case "photos":
                return self.photos(field, value, place)
        raise TypeError(f"field {field.key}: nothing checks a {field.kind}")

    def text(self, value: Any, place: str, longest: int | None, *, one_line: bool) -> Any:
        if not isinstance(value, str):
            return self.wrong(place, NOT_TEXT)
        if longest is not None and len(value) > longest:
            return self.wrong(place, TOO_LONG, max=longest)
        if one_line and not is_one_line(value):
            return self.wrong(place, NOT_ONE_LINE)
        if not _NOTE.fullmatch(value) or _SURROGATE.search(value):
            return self.wrong(place, BAD_CHARACTERS)
        return value

    def number(self, field: Field, value: Any, place: str) -> Any:
        if type(value) is not int:  # nor a bool
            return self.wrong(place, NOT_A_NUMBER)
        low = -NUMBER_MAX if field.min is None else field.min
        high = NUMBER_MAX if field.max is None else field.max
        if value < low:
            return self.wrong(place, TOO_SMALL, min=low)
        if value > high:
            return self.wrong(place, TOO_LARGE, max=high)
        return value

    def counted(self, field: Field, value: dict, place: str) -> Any:
        """From what the sender saw to what they want. Only the second must fit the field:
        whether the difference does, the module sees with what is there now."""
        if value.keys() != {"from", "to"} or type(value["from"]) is not int:
            return self.wrong(place, NOT_A_NUMBER)
        if abs(value["from"]) > NUMBER_MAX:
            return self.wrong(place, NOT_A_NUMBER)
        to = self.number(field, value["to"], place)
        return to if to is _WRONG else {"from": value["from"], "to": to}

    def money(self, field: Field, value: Any, place: str) -> Any:
        currency = self.currency()
        parts = {
            "label": _named(field.label),
            "example": format_amount(24 * 10 ** CURRENCIES[currency], currency),
        }
        if not isinstance(value, str) or len(value) > MONEY_MAX:
            return self.wrong(place, NOT_MONEY, **parts)
        try:
            return format_amount(parse_amount(value, currency), currency)
        except AmountError as error:
            if error.unclear:
                return self.wrong(place, UNCLEAR_MONEY, **parts)
            if error.message == NOT_AN_AMOUNT:
                return self.wrong(place, NOT_MONEY, **parts)
            return self.wrong(place, error.message)

    def date(self, value: Any, place: str) -> Any:
        try:
            return date.fromisoformat(value).isoformat()
        except (TypeError, ValueError):
            return self.wrong(place, NOT_A_DATE)

    def datetime(self, value: Any, place: str) -> Any:
        try:
            read = datetime.fromisoformat(value)
            if read.tzinfo is None:
                return self.wrong(place, NOT_A_TIME)
            read.astimezone(UTC)  # one at the very end of time has none
            return read.isoformat()
        except (TypeError, ValueError, OverflowError):
            return self.wrong(place, NOT_A_TIME)

    def tags(self, value: Any, place: str, most: int | None, *, empty: bool = False) -> Any:
        """A list of texts. One that is wrong is told at the field itself."""
        if not isinstance(value, list):
            return self.wrong(place, NOT_A_LIST)
        if len(value) > (TAGS_MAX if most is None else most):
            return self.wrong(place, TOO_MANY, max=TAGS_MAX if most is None else most)
        for each in value:
            if not empty and _nothing(each):
                return self.wrong(place, EMPTY_TEXT)
            if self.text(each, place, TAG_MAX, one_line=True) is _WRONG:
                return _WRONG
        return value

    def related(self, field: Field, value: Any, place: str) -> Any:
        if not field.many:
            return value if _is_id(value) else self.wrong(place, NOT_A_CHOICE)
        if not isinstance(value, list):
            return self.wrong(place, NOT_A_LIST)
        if len(value) > LIST_MAX:
            return self.wrong(place, TOO_MANY, max=LIST_MAX)
        if not all(_is_id(each) for each in value):
            return self.wrong(place, NOT_A_CHOICE)
        return list(dict.fromkeys(value))

    # --- rows and photos ----------------------------------------------------------------------

    def parts(
        self, field: Field, value: Any, place: str, keys: tuple[str, ...]
    ) -> dict[str, list] | None:
        """What changes, under some of `keys`, each no longer than the field may be: there
        aren't more to take away or to put in order. None when it was refused."""
        if (
            not isinstance(value, dict)
            or value.keys() - set(keys)
            or not all(isinstance(each, list) for each in value.values())
        ):
            self.wrong(place, NOT_A_CHANGE, keys=", ".join(keys))
            return None
        for each in value.values():
            self.limit(field, each, place)
        return None if place in self.places else value

    def limit(self, field: Field, sent: list, place: str) -> None:
        """How many: exact for a new item. Of a change, the module sees how many are left."""
        most = LIST_MAX if field.max_items is None else field.max_items
        if len(sent) > most:
            self.wrong(place, TOO_MANY, max=most)
        elif self.adding and field.min_items and len(sent) < field.min_items:
            self.wrong(place, TOO_FEW, min=field.min_items)

    def once(self, keys: list, place: str) -> None:
        if len(set(keys)) != len(keys):
            self.wrong(place, TWICE)

    def rows(self, field: Field, value: Any, place: str) -> Any:
        if self.adding:
            if not isinstance(value, list):
                return self.wrong(place, NOT_A_LIST)
            return self.set_rows(field, value, [], place)
        keys = ("set", "remove", "columns") if field.columns_from else ("set", "remove")
        parts = self.parts(field, value, place, keys)
        if parts is None:
            return _WRONG
        removed = parts.get("remove", [])
        if not all(_is_id(each) for each in removed):
            return self.wrong(place, NOT_AN_ID)
        rows = self.set_rows(field, parts.get("set", []), removed, place)
        out = {"set": rows, "remove": removed}
        if "columns" in parts:
            most = self.tags_of(field).max_items
            out["columns"] = self.tags(parts["columns"], place, most)
        elif rows is not _WRONG and any("options" in row for row in parts.get("set", [])):
            return self.wrong(place, NO_COLUMNS)
        return out

    def tags_of(self, field: Field) -> Field:
        """The field whose tags name the columns of the rows `field`."""
        [tags] = [each for each in self.each.fields if each.key == field.columns_from]
        return tags

    def set_rows(self, field: Field, rows: list, removed: list[str], place: str) -> Any:
        self.limit(field, rows, place)
        if place in self.places:
            return _WRONG
        if not all(isinstance(row, dict) and _is_id(row.get("id")) for row in rows):
            return self.wrong(place, NEW_ROW_ID if self.adding else NOT_AN_ID)
        if self.adding and not all(row["id"].startswith(NEW_ROW) for row in rows):
            return self.wrong(place, NEW_ROW_ID)
        self.once([*(row["id"] for row in rows), *removed], place)
        return [self.row(field, row, f"{place}.{n}.") for n, row in enumerate(rows)]

    def row(self, field: Field, row: dict, at: str) -> dict:
        new = row["id"].startswith(NEW_ROW)
        out, also = {"id": row["id"]}, frozenset({"id"})
        if field.columns_from:
            also |= {"options"}
            if "options" in row or new:
                sent, most = row.get("options", []), self.tags_of(field).max_items
                out["options"] = self.tags(sent, at + "options", most, empty=True)
        check = self.new if new else self.changes
        return out | check(field.fields, row, at, field.one or "row", also)

    def photos(self, field: Field, value: Any, place: str) -> Any:
        if self.adding:
            if not isinstance(value, list):
                return self.wrong(place, NOT_A_LIST)
            return self.set_photos(field, value, [], place)
        parts = self.parts(field, value, place, ("set", "remove", "order"))
        if parts is None:
            return _WRONG
        removed, order = parts.get("remove", []), parts.get("order", [])
        if not all(isinstance(key, str) and MEDIA_KEY.fullmatch(key) for key in removed + order):
            return self.wrong(place, NOT_A_PHOTO)
        self.once(order, place)
        photos = self.set_photos(field, parts.get("set", []), removed, place)
        return {"set": photos, "remove": removed, "order": order}

    def set_photos(self, field: Field, photos: list, removed: list[str], place: str) -> Any:
        self.limit(field, photos, place)
        if place in self.places:
            return _WRONG
        for photo in photos:
            key = photo.get("media") if isinstance(photo, dict) else None
            if not isinstance(key, str) or not MEDIA_KEY.fullmatch(key):
                return self.wrong(place, NOT_A_PHOTO)
        self.once([*(photo["media"] for photo in photos), *removed], place)
        rows = _new_rows(self.sent.get(field.for_rows)) if field.for_rows else frozenset()
        return [self.photo(field, photo, rows, f"{place}.{n}.") for n, photo in enumerate(photos)]

    def photo(self, field: Field, photo: dict, new_rows: frozenset[str], at: str) -> dict:
        """`url` is only read: one that is sent back with the rest is passed over."""
        self.known((), photo, at, _PHOTO_KEYS)
        out = {"media": photo["media"]}
        if self.adding or "alt" in photo:
            alt = photo.get("alt") or ""
            out["alt"] = self.text(alt, at + "alt", TAG_MAX, one_line=False)
            if alt and not field.captions:
                self.wrong(at + "alt", NO_CAPTION)
        if self.adding or "for" in photo:
            out["for"] = row = photo.get("for")
            new = isinstance(row, str) and row.startswith(NEW_ROW)
            if row is None:
                pass
            elif (
                not field.for_rows
                or not _is_id(row)
                or (self.adding or new)
                and (row not in new_rows)
            ):
                self.wrong(at + "for", NO_SUCH_ROW)
        return out
