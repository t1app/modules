"""The providers this server offers: `settings.TAKEONE_PAYMENT_PROVIDERS`, a list of
dotted paths to provider classes, each made once, on first use (not at start-up)."""

from functools import cache

from django.conf import settings
from django.utils.module_loading import import_string

from .base import PaymentProvider

DEFAULT_PROVIDERS = ["takeone_payments.stripe.StripeProvider"]


@cache
def providers() -> dict[str, PaymentProvider]:
    """Every provider by its key, in the setting's order."""
    found: dict[str, PaymentProvider] = {}
    for path in getattr(settings, "TAKEONE_PAYMENT_PROVIDERS", DEFAULT_PROVIDERS):
        made = import_string(path)()
        found[made.key] = made
    return found


def provider(key: str) -> PaymentProvider:
    """The provider `key` (KeyError if this server doesn't offer it)."""
    return providers()[key]
