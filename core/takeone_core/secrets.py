"""Secrets a website keeps for an outside service, such as its owner's key of a mail account:
sealed with Fernet (AES in CBC with an HMAC, from `cryptography`) under `TAKEONE_SECRETS_KEY`,
so the database alone gives none of them away (docs/decisions/security.md).

The setting is one Fernet key, or several separated by commas: the first seals, any of them
opens, so a key can be changed without losing what the old one sealed (seal again, then drop the
old key). A sealed text is never logged, exported, taken along to a self-host or given in an
answer, and the plain one is shown only by its last four characters (`last_four`). No error
here holds either."""

from __future__ import annotations

from django.conf import settings


class SecretsUnavailable(Exception):
    """The server has no TAKEONE_SECRETS_KEY, or one that isn't a Fernet key."""


class CannotOpen(Exception):
    """A sealed text that no key of the setting opens: changed, or sealed elsewhere."""


def _keys():
    from cryptography.fernet import Fernet, MultiFernet

    given = [k.strip() for k in str(getattr(settings, "TAKEONE_SECRETS_KEY", "")).split(",")]
    given = [k for k in given if k]
    if not given:
        raise SecretsUnavailable("TAKEONE_SECRETS_KEY is not set")
    try:
        return MultiFernet([Fernet(key) for key in given])
    except (ValueError, TypeError):
        raise SecretsUnavailable("TAKEONE_SECRETS_KEY is not a Fernet key") from None


def seal(plain: str) -> str:
    """`plain`, sealed: a text to keep."""
    return _keys().encrypt(plain.encode()).decode("ascii")


def open_sealed(sealed: str) -> str:
    """What `seal` was given; CannotOpen when no key opens it."""
    from cryptography.fernet import InvalidToken

    try:
        return _keys().decrypt(sealed.encode("ascii")).decode()
    except (InvalidToken, UnicodeError, ValueError):
        raise CannotOpen("the secret can't be opened") from None


def last_four(plain: str) -> str:
    """What may be shown of a secret: "…" and its last four characters (none of a short one)."""
    return f"…{plain[-4:]}" if len(plain) >= 12 else "…"


def new_key() -> str:
    """A new key for the setting."""
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode("ascii")
