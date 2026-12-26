"""Addresses that stopped the emails, remembered after their client is deleted (docs/specs/2026-12-
26-clients-and-follow-ups-design.md, part 6): the least that has to be kept to honour the
objection. Each is kept as an HMAC-SHA256 of the address, with a random secret of the website's
own (SuppressionSecret, one row), so the table names nobody, and one website's digests mean
nothing on another. The same secret signs the links to stop (unsubscribe.py)."""

import hashlib
import hmac

from .addresses import normal_form
from .consent import set_emails
from .models import Client, Erased, Suppression, SuppressionSecret


def secret() -> str:
    """The website's own secret, made when first needed."""
    row, _ = SuppressionSecret.objects.get_or_create(pk=1)  # it also waits out a second maker
    return row.secret


def secret_if_made() -> str | None:
    """The website's own secret, or None while it has none (nothing was signed with it yet)."""
    return SuppressionSecret.objects.filter(pk=1).values_list("secret", flat=True).first()


def digest(email: str) -> str:
    """Of an address, in its normal form (addresses.normal_form), however it is written."""
    return hmac.new(secret().encode(), normal_form(email).encode(), hashlib.sha256).hexdigest()


def remember(email: str) -> None:
    """Keep that `email` stopped the emails."""
    Suppression.objects.get_or_create(digest=digest(email))


def erase(emails: list[str]) -> None:
    """Keep that the clients of `emails` were deleted, and tell a marketing app after the
    commit (contracts.audience.people_deleted), so it deletes them there too."""
    import functools

    from django.db import transaction

    if not emails:
        return
    for email in emails:
        Erased.objects.get_or_create(digest=digest(email))
    transaction.on_commit(functools.partial(_tell_deleted, tuple(emails)))


def _tell_deleted(emails: tuple[str, ...]) -> None:
    from takeone_core.contracts.audience import people_deleted

    people_deleted.send_robust(sender=Client, emails=emails)


def is_erased(email: str) -> bool:
    return Erased.objects.filter(digest=digest(email)).exists()


def is_suppressed(email: str) -> bool:
    return Suppression.objects.filter(digest=digest(email)).exists()


def stop_if_suppressed(client: Client) -> bool:
    """A client just made: stopped again if its address stopped before. Whether it was."""
    if not is_suppressed(client.email):
        return False
    set_emails(client, "stopped", "suppressed")
    return True
