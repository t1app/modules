"""Purge the shop's public data from the edge cache when the catalogue changes.

The public shop endpoints carry `Cache-Tag: shop-<SiteTheme.pk>`. Every catalogue
write, switching the shop on or off, and a change to a setting the public answers
show (the low-stock line, the currency, paying on delivery) purges that tag, and so does a change to
whether the website can take payments (they show `can_buy`, the shop's pages too):
payments switched on or off, or its readiness changing
(`takeone_core.contracts.payments.readiness_changed`), and an image of the website turned
or its focal point moved (`takeone_core.contracts.modules.media_changed`: they show the
photos' sizes, versions and focal points). Each purges that tag once the transaction
commits, once per transaction (a bulk save or a
bulk action makes many changes), and once more a minute later: a page made just before the
change can reach the edge just after the purge. A failed purge is tried again until it has
worked, never raised (`takeone_core.cache.forget`).
"""

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from django.db import transaction
from takeone_core.cache import forget
from takeone_core.contracts.modules import media_changed, module_switched, settings_changed
from takeone_core.contracts.payments import readiness_changed
from takeone_core.themes.models import SiteTheme

logger = logging.getLogger(__name__)


class _Purge:
    """One scheduled purge of `tag`; `done` once it has run (a test's
    captureOnCommitCallbacks runs callbacks but leaves them in the list).

    `forget` is asked only after the commit: its job for later has a lock that every order of
    the shop takes, and two that hold stock would wait for each other."""

    def __init__(self, tag: str):
        self.tag = tag
        self.done = False
        self.__qualname__ = type(self).__qualname__  # Django names it when it logs that it failed

    def __call__(self):
        self.done = True
        forget([self.tag], twice=True)


def _waiting(tag: str) -> bool:
    """A purge of `tag` already waits for this transaction's commit. A rolled-back
    savepoint takes its callbacks with it, so they don't count."""
    connection = transaction.get_connection()
    return connection.in_atomic_block and any(
        isinstance(callback, _Purge) and callback.tag == tag and not callback.done
        for _, callback, _ in connection.run_on_commit
    )


_holding = threading.local()


@contextmanager
def held() -> Iterator[None]:
    """Hold the purges asked for inside the block and make one at its end (also when
    it raises): for work that commits many transactions one after another (a scrape
    job), which the once-per-transaction rule can't merge."""
    depth = getattr(_holding, "depth", 0)
    if depth == 0:
        _holding.wanted = False
    _holding.depth = depth + 1
    failed = True
    try:
        yield
        failed = False
    finally:
        _holding.depth = depth
        if depth == 0 and _holding.wanted:
            _holding.wanted = False
            try:
                purge_shop()
            except Exception:
                # Never hide the block's own error behind the purge's.
                logger.exception("The shop's held purge failed; shop data may be stale.")
                if not failed:
                    raise


def purge_shop() -> None:
    """Purge the current website's shop data after the current transaction commits,
    once however many changes the transaction makes (or once at the end of `held`)."""
    if getattr(_holding, "depth", 0):
        _holding.wanted = True
        return
    site = SiteTheme.objects.first()
    if site is None:  # still being set up: nothing is cached yet
        return
    tag = f"shop-{site.pk}"
    if not _waiting(tag):
        transaction.on_commit(_Purge(tag), robust=True)


def _module_switched(sender, module, enabled, **kwargs):
    if module in ("shop", "payments"):  # payments: `can_buy`
        purge_shop()


def _readiness_changed(sender, **kwargs):
    purge_shop()


def _media_changed(sender, **kwargs):
    purge_shop()


# Settings that change public answers: availability is measured against the low-stock
# line, prices are shown in the currency, and paying on delivery is a way to buy.
PUBLIC_SETTINGS = frozenset({"low_stock_line", "currency", "pay_on_delivery"})


def _settings_changed(sender, module, keys, **kwargs):
    if module == "shop" and PUBLIC_SETTINGS & set(keys):
        purge_shop()


def connect() -> None:
    module_switched.connect(_module_switched, dispatch_uid="takeone_shop.purge_on_switch")
    settings_changed.connect(_settings_changed, dispatch_uid="takeone_shop.purge_on_settings")
    media_changed.connect(_media_changed, dispatch_uid="takeone_shop.purge_on_media")
    readiness_changed.connect(_readiness_changed, dispatch_uid="takeone_shop.purge_on_payments")
