"""What a form asks, out of the website's own texts (`src/content.json` of the published version):
there is no second description of a form.

- **A form exists** when its prefix has the texts `<prefix>.send` and `<prefix>.thanks`. One that
  asks for a password or the number on the back of a card is none: that would stand in the email.
- **It takes an answer named `x`** only when it asks for it: when `<prefix>.x.label` is there, or at
  least some text below `<prefix>.x`, as an address has that stands under a title of its own. Its
  label is then the name in words. In a repeated group the name `guests.0.name` belongs to
  `<prefix>.guests.name`. The lines of an address, which come as a row, have their labels without
  that last word, `<prefix>.address.street`, and its `country` may have none: nobody was asked.
- **A choice** among `<prefix>.x.options` is shown by its label. One that isn't there is kept as it
  was written: whether a form lets one write one's own is not in its texts, nor are the options that
  a page asks for elsewhere.

So a stranger can't make the owner read a question the website never asked. What the texts don't
say (required, the least, the most), the server doesn't know and doesn't check."""

import html
import json
import re
from dataclasses import dataclass

from django.core.cache import cache
from takeone_core.themes.content import CONTENT_PATH, KEY_RE
from takeone_core.themes.models import SiteTheme

from .limits import KEY_MAX, TEXT_MAX

NAME = re.compile(r"[a-z0-9-]{1,60}")  # of a field: one word of a key
SECRET = frozenset({"password", "cvc", "cvv"})  # words of a name
# The lines of an address (packages/kit/src/choices/address.ts).
ADDRESS = frozenset({"country", "street", "number", "more", "postcode", "city", "region"})

_TAG = re.compile(r"<[^>]*>")
_CACHE_SECONDS = 60 * 60


def plain(text: str) -> str:
    """A text of the website without its markup, on one line."""
    return " ".join(html.unescape(_TAG.sub("", text)).split())


@dataclass(frozen=True)
class FormTexts:
    prefix: str
    texts: dict  # those below the prefix, by what follows it
    page: str  # what the page is called that its prefix begins with
    yes: str
    no: str

    @property
    def name(self) -> str:
        """What the owner knows it by: its title, or the button that opens it; else its page and
        its own button."""
        title = self._text("title") or self._text("label")
        named = title or " · ".join(part for part in (self.page, self._text("send")) if part)
        return named[:200]

    def label(self, name: str, group: str = "") -> str:
        """The label of an answer, or of a cell in a row of the group; "" when the form doesn't ask
        for it."""
        if not NAME.fullmatch(name):
            return ""
        at = f"{group}.{name}" if group else name
        found = self._text(f"{at}.label")
        if not found and group and name in ADDRESS:
            found = self._text(at)
        if not found and (self._asks(at) or (name == "country" and self._text(f"{group}.street"))):
            found = name.replace("-", " ").capitalize()
        return found[:TEXT_MAX]

    def _asks(self, at: str) -> bool:
        return bool(at) and any(key.startswith(f"{at}.") for key in self.texts)

    def shown(self, at: str, value: str) -> str:
        """A choice as the visitor saw it."""
        options = self.texts.get(f"{at}.options")
        for option in options if isinstance(options, list) else ():
            label = option.get("label")
            if isinstance(label, str) and value in (option.get("value"), plain(label)):
                return plain(label)
        return value

    def mark(self, at: str, number: str) -> str:
        """A number as the visitor gave it: a rating with its word and its best (RatingField)."""
        marks = self.texts.get(f"{at}.marks")
        if isinstance(marks, list) and number.isdigit() and 0 < int(number) <= len(marks):
            word = marks[int(number) - 1].get("label")
            word = plain(word) if isinstance(word, str) else ""
            return f"{number} / {len(marks)}" + (f" ({word})" if word else "")
        if self._text(f"{at}.low") or self._text(f"{at}.high"):
            return f"{number} / 10"
        return number

    def _text(self, at: str) -> str:
        text = self.texts.get(at)
        return plain(text) if isinstance(text, str) else ""


def form(prefix: str) -> FormTexts | None:
    """The form `prefix` of the published website, or None when it has none."""
    if len(prefix) > KEY_MAX or not KEY_RE.match(prefix):
        return None
    version = SiteTheme.objects.select_related("published_version").get().published_version
    if version is None:
        return None
    # A version never changes. What isn't a form is asked again: only few can be kept.
    kept = f"forms:{version.commit}:{prefix}"
    found = cache.get(kept)
    if found is None:
        found = _read(prefix, json.loads(version.files[CONTENT_PATH]))
        if found is not None:
            cache.set(kept, found, _CACHE_SECONDS)
    return found


def _read(prefix: str, content: dict) -> FormTexts | None:
    start = f"{prefix}."
    texts = {
        key.removeprefix(start): text for key, text in content.items() if key.startswith(start)
    }
    if not all(isinstance(texts.get(slot), str) for slot in ("send", "thanks")):
        return None
    if any(SECRET & set(re.split(r"[.-]", key)) for key in texts):
        return None

    def text(key: str, otherwise: str) -> str:
        found = content.get(key)
        return plain(found) if isinstance(found, str) else otherwise

    return FormTexts(
        prefix=prefix,
        texts=texts,
        page=text(f"site.pages.{prefix.split('.')[0]}.title", ""),
        yes=text("site.choices.yes", "Yes"),
        no=text("site.choices.no", "No"),
    )
