"""URL slugs from names in any script people write product names in: Cyrillic
(Bulgarian, then Russian and Ukrainian letters) is transliterated, Latin letters NFKD
can't split (ł, ß, ı, ø, ...) are spelled out, and other Latin accents are dropped.

`slug_for` only finds a slug that is free now: two creates can still race for it, so
the service retries on the unique constraint's IntegrityError."""

import re
import secrets
import unicodedata
from collections.abc import Callable

SLUG_MAX = 60  # fits a category slug; product slugs may be longer when typed

# Bulgarian's official transliteration (ъ -> a, щ -> sht), with Russian's own letters.
CYRILLIC = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "sht", "ъ": "a", "ь": "", "ю": "yu", "я": "ya",
    "ё": "yo", "ы": "y", "э": "e",
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g",  # Ukrainian (ї, є as at a word's start)
}  # fmt: skip
# Latin letters with no NFKD decomposition (it would drop them); lowercase, as the
# name is lowercased first.
LATIN = {
    "ł": "l", "ß": "ss", "ı": "i", "æ": "ae", "ø": "o", "đ": "d", "ð": "d", "þ": "th",
    "œ": "oe",
}  # fmt: skip
LETTERS = {**CYRILLIC, **LATIN}
TRIES = 50  # numbered slugs tried before a random suffix


def _transliterate(text: str) -> str:
    text = text.lower().replace("ьо", "yo")  # Bulgarian: шофьор -> shofyor
    return "".join(LETTERS.get(char, char) for char in text)


# The shop's own pages under its index prefix (prepared.py): a category (or a product,
# should the two prefixes meet) never takes one of these addresses, or its page would be
# hidden behind the shop's cart, checkout, thank-you or wishlist page.
RESERVED = frozenset({"cart", "checkout", "order", "wishlist"})


def slugify(name: str) -> str:
    """Lowercase ASCII letters, digits and single hyphens; may be empty."""
    ascii_text = (
        unicodedata.normalize("NFKD", _transliterate(name)).encode("ascii", "ignore").decode()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug[:SLUG_MAX].rstrip("-")


def slug_for(name: str, taken: Callable[[str], bool], fallback_prefix: str) -> str:
    """A free slug for `name`: its slug, else with `-2` ... `-51` added, else with a
    random suffix. A name with nothing to keep (`!!!`) uses `fallback_prefix`
    (`product`, `category`)."""
    base = slugify(name) or fallback_prefix
    if not taken(base):
        return base
    for number in range(2, TRIES + 2):
        candidate = _with_suffix(base, f"-{number}")
        if not taken(candidate):
            return candidate
    while True:  # crowded: a short random suffix (8 hex digits) is free at once
        candidate = _with_suffix(base, f"-{secrets.token_hex(4)}")
        if not taken(candidate):
            return candidate


def _with_suffix(base: str, suffix: str) -> str:
    return base[: SLUG_MAX - len(suffix)].rstrip("-") + suffix
