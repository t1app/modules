"""What a visitor sent, read against the form's texts (`read`): each answer under its label, as the
owner will read it. It may be any JSON, from anybody.

An answer is a text, a number, yes or no, several texts, the rows of a repeated group (or the one
row of an address), or files, `{"files": [<token>, …]}` (visitors.send_file). Everything becomes
plain text: an address is only read, never opened, and nothing is ever HTML."""

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django_countries import countries
from takeone_core.text import is_one_line

from .limits import ANSWERS_MAX, FILES_MAX, MIN_SECONDS, ROWS_MAX, TEXT_MAX, WHOLE_MAX
from .texts import FormTexts

# What the kit's <Honeypot> puts among the answers: a field that no person meets, and how many
# seconds the form was there. They say who sent it and are never kept.
TRAP, TOOK = "homepage", "seconds"
WRONG = "wrong"  # the slot of a field's own words for what is wrong with it
DEPTH_MAX = 2  # a row, and in it an address

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f  ‪-‮⁦-⁩]")
_SURROGATE = re.compile("[\ud800-\udfff]")
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
_MOMENT = re.compile(rf"{_DAY.pattern}T\d\d:\d\d")
_CODE = re.compile(r"[A-Z]{2}")

_EMAIL = frozenset({"email", "mail"})
_PHONE = frozenset({"phone", "tel", "telephone", "mobile"})
_NAMES = frozenset({"name", "full-name", "your-name", "contact-name"})


class NotThisForm(ValueError):
    """It isn't what the form's own page sends."""


class Wrong(Exception):
    """Answers that can't be taken: by the field's name, the slot of what is wrong."""

    def __init__(self, names: dict[str, str]):
        super().__init__("wrong answers")
        self.names = names


@dataclass
class Part:
    """One answer under its label. `files`: the tokens of the files it names, whose names stand in
    `text` once they are known."""

    name: str
    label: str
    text: str
    files: tuple[str, ...] = ()


@dataclass
class Read:
    parts: list[Part] = field(default_factory=list)
    name: str = ""
    email: str = ""
    phone: str = ""

    @property
    def files(self) -> list[str]:
        return [token for part in self.parts for token in part.files]


def cleaned(text: str) -> str:
    """Without control characters, half characters and the marks that turn the writing round;
    line breaks stay."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _SURROGATE.sub("", _CONTROL.sub("", text)).strip()


def read(form: FormTexts, sent: dict) -> Read:
    """The answers of `sent`, those that are empty left out. Raises NotThisForm and Wrong."""
    if len(sent) > ANSWERS_MAX:
        raise NotThisForm
    reader = _Reader(form)
    found = Read()
    for name, value in sent.items():
        label = form.label(name)
        if not label:
            raise NotThisForm
        for part in reader.parts(name, label, value):
            found.parts.append(part)
    if reader.wrong:
        raise Wrong(reader.wrong)
    if not found.parts:  # nobody has anything to read
        raise NotThisForm
    if len(found.files) > FILES_MAX or len(set(found.files)) != len(found.files):
        raise NotThisForm
    _who(found, sent)
    return found


def by_a_machine(form: FormTexts, sent: dict) -> bool:
    """Whether the hidden field was filled in, or the form was sent sooner than one reads it. Takes
    the two out of `sent`, unless the form itself asks for something of that name."""
    trap = None if form.label(TRAP) else sent.pop(TRAP, None)
    took = None if form.label(TOOK) else sent.pop(TOOK, None)
    is_fast = isinstance(took, int | float) and took < MIN_SECONDS
    return bool(trap) or is_fast


class _Reader:
    def __init__(self, form: FormTexts):
        self.form = form
        self.wrong: dict[str, str] = {}
        self.length = 0

    def parts(self, name: str, label: str, value) -> Iterator[Part]:
        """The answer; for a group one part for all its rows, and one for each file in them."""
        if _is_rows(value):
            files: list[Part] = []
            text = self.rows(name, name, value, files, 1)
            if text:
                yield Part(name, label, text)
            for each in files:
                yield Part(each.name, f"{label}, {each.label}", "", each.files)
        elif isinstance(value, dict):
            if tokens := _tokens(value):
                yield Part(name, label, "", tokens)
        elif text := self.text(name, name, value):
            yield Part(name, label, text)

    def rows(self, at: str, place: str, rows: list, files: list[Part], depth: int) -> str:
        """The rows as lines, `1. Name: Ana, Age: 5`; one alone without its number. `at` is where
        the group's texts are, `place` what the page calls it: `guests.0.address`."""
        if len(rows) > ROWS_MAX or depth > DEPTH_MAX:
            raise NotThisForm
        lines = []
        for n, row in enumerate(rows):
            if len(row) > ANSWERS_MAX:
                raise NotThisForm
            cells = []
            for name, value in row.items():
                label = self.form.label(name, at)
                if not label:
                    raise NotThisForm
                cell, there = f"{at}.{name}", f"{place}.{n}.{name}"
                if _is_rows(value):
                    text = self.rows(cell, there, value, files, depth + 1)
                elif isinstance(value, dict):
                    text = ""
                    if tokens := _tokens(value):
                        files.append(Part(there, f"{n + 1}. {label}", "", tokens))
                else:
                    text = self.text(cell, there, value)
                if text:
                    cells.append(f"{label}: {text}")
            if cells:
                lines.append(", ".join(cells))
        if len(lines) == 1 and len(rows) == 1:
            return lines[0]
        return "\n".join(f"{n}. {line}" for n, line in enumerate(lines, start=1))

    def text(self, at: str, place: str, value) -> str:
        """`value` as one reads it: a choice by its label, yes or no in the website's language."""
        match value:
            case None:
                return ""
            case bool():
                return self.form.yes if value else self.form.no
            case str():
                text = self.written(at, value)
            case int() | float():
                if isinstance(value, float) and not math.isfinite(value):
                    raise NotThisForm
                number = str(int(value) if value == int(value) else value)
                text = self.form.mark(at, number)
            case list():
                if len(value) > ROWS_MAX or not all(isinstance(each, str) for each in value):
                    raise NotThisForm
                texts = [self.written(at, each) for each in value]
                between = len(texts) == 2 and all(_DAY.fullmatch(each) for each in texts)
                text = (" – " if between else ", ").join(each for each in texts if each)
            case _:
                raise NotThisForm
        self.length += len(text)
        if self.length > WHOLE_MAX:
            raise NotThisForm
        if len(text) > TEXT_MAX:
            self.wrong[place] = WRONG
        return text

    def written(self, at: str, value: str) -> str:
        """A text as the visitor saw it: a choice by its label, a country by its name."""
        text = cleaned(value)
        if _MOMENT.fullmatch(text):
            return text.replace("T", " ")
        if "country" in re.split(r"[.-]", at) and _CODE.fullmatch(text):
            return countries.name(text) or text
        return self.form.shown(at, text)


def _is_rows(value) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(row, dict) for row in value)


def _tokens(value: dict) -> tuple[str, ...]:
    tokens = value.get("files")
    if set(value) != {"files"} or not isinstance(tokens, list) or len(tokens) > FILES_MAX:
        raise NotThisForm
    if not all(isinstance(token, str) and token for token in tokens):
        raise NotThisForm
    return tuple(tokens)


def _who(found: Read, sent: dict) -> None:
    """Who wrote, by the names that such answers have."""

    def one_line(name: str) -> str:
        value = sent.get(name)
        text = cleaned(value) if isinstance(value, str) else ""
        return text[:200] if is_one_line(text) else ""

    for name in sent:
        words = set(name.split("-"))
        if not found.email and words & _EMAIL:
            found.email = _address(one_line(name))
        elif not found.phone and words & _PHONE:
            found.phone = one_line(name)
        elif not found.name and name in _NAMES:
            found.name = one_line(name)
    if not found.name:
        both = (one_line("first-name"), one_line("last-name"))
        found.name = " ".join(filter(None, both))[:200]


def _address(text: str) -> str:
    try:
        validate_email(text)
    except ValidationError:
        return ""
    return text if len(text) <= 254 else ""
