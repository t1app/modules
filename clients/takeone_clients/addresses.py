"""A client's email address and language, as they are kept: whoever gave them, the owner or a
module's happening.

An address may be in any alphabet (`ünal@exämple.com`). It has one normal form, this module's,
and it is the only rule (`normal_form`): stripped; the part before the @ in Unicode NFC and
Python's lower case; the domain as its one ASCII spelling, the A-label of UTS #46
(`xn--exmple-cua.com`), so every way of writing one domain (its case, fullwidth letters, the
Unicode and the `xn--` forms) is one client and one suppression digest, and the mail server
gets it as it is. IDNA 2008, not Python's codec of 2003: `straße.de` stays itself, never
`strasse.de`, which may be someone else's. The database keeps the address as it is given (its
unique email makes one client an address); it doesn't lower-case on its own, as its `lower()`
may differ from Python's for a letter that isn't ASCII."""

import unicodedata

import idna
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from takeone_core.text import language_tag  # the one rule of a language tag, the shop's too

__all__ = ["language_tag", "normal_form", "normalise_email"]

MAX_EMAIL = 254  # of the normal form, the domain's ASCII spelling counted
MAX_LOCAL = 64
_validate_email = EmailValidator()
# A letter, a mark or a digit of any alphabet may stand in the part before the @ (RFC 6531).
_WORDLIKE = ("L", "M", "N")


def _a_label(domain: str) -> str | None:
    """The domain's one ASCII spelling, or None when IDNA 2008 has none for it."""
    try:
        return idna.encode(domain, uts46=True).decode("ascii")
    except (idna.IDNAError, UnicodeError):  # an empty label, one too long, a refused character
        return None


def _lower(text: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).lower())


def _parts(raw: str) -> tuple[str, str, str | None]:
    """The part before the @, normal; the domain as given; its ASCII spelling, if it has one."""
    local, at, domain = raw.strip().rpartition("@")
    if not at:
        return _lower(domain), "", None
    return _lower(local), domain, _a_label(domain) if domain else None


def normal_form(raw: str) -> str:
    """`raw` in the normal form, whether or not it is a valid address (a domain without an
    ASCII spelling is kept in NFC and lower case)."""
    local, domain, ascii_domain = _parts(raw)
    if "@" not in raw:
        return local
    return f"{local}@{ascii_domain or _lower(domain)}"


def normalise_email(raw) -> str | None:
    """`raw` in the normal form, or None when it isn't one valid address. The part before the @
    may hold the letters, marks and digits of any alphabet besides what an ASCII address may;
    the domain has to have an ASCII spelling (IDNA 2008, UTS #46)."""
    if not isinstance(raw, str) or "@" not in raw:
        return None
    local, _, ascii_domain = _parts(raw)
    if not local or len(local) > MAX_LOCAL or ascii_domain is None:
        return None
    email = f"{local}@{ascii_domain}"
    if len(email) > MAX_EMAIL:
        return None
    if any(not c.isascii() and unicodedata.category(c)[0] not in _WORDLIKE for c in local):
        return None
    # Each letter of another alphabet counts as an ASCII one: the rest is checked as usual.
    stand_in = "".join(c if c.isascii() else "a" for c in local)
    try:
        _validate_email(f"{stand_in}@{ascii_domain}")
    except ValidationError:
        return None
    return email
