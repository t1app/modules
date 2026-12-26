"""The sender of a website's mail (`contracts.notify.Senders`, registered in apps.ready):

- the website's own account (account.sending_account: the module on, its domain verified, no
  refusal since), from the account's address in the website's name;
- else the platform's, `TAKEONE_SENDER`, with its key, when it is a provider here;
- else None, and core sends through its own SMTP.

When the own account refuses a send ("refused", error "account": a revoked key), the account is
marked refused and core asks once more, which gives the platform's sender; only then, since a
service's key for a repeat ("later", "unknown") holds within one account alone, and the message
may have gone on the first. Each message a provider takes is routed to the website it was sent
from (routing.models), so that the provider's events about it reach that website alone."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from takeone_core import secrets
from takeone_core.contracts.notify import Message, Provider, Sent
from takeone_core.contracts.platform import site_details
from takeone_core.tenancy.context import current_tenant

from .providers import provider
from .routing.models import MessageRoute

logger = logging.getLogger("takeone.mail")

KEEP = timedelta(days=30)  # a route: a bounce or a complaint comes within days
FORGET_EVERY = 3600.0  # seconds between two clean-ups of old routes in one process
_forgotten = {"at": float("-inf")}
_forgetting = threading.Lock()


@dataclass(frozen=True)
class Routed:
    """A provider with an account's key, as core's sender."""

    provider: Provider
    account: str = field(repr=False)

    @property
    def name(self) -> str:
        return self.provider.name

    @property
    def ref(self) -> str:
        return f"{self.provider.name}:platform"

    def send(self, message: Message, *, wait: float, within: float) -> Sent:
        sent = self.provider.send(self.account, message, wait=wait, within=within)
        if sent.message_id and sent.outcome in ("sent", "unknown"):
            _route(self.provider.name, sent.message_id)
        return sent


def _route(provider_name: str, message_id: str) -> None:
    """Keep which website sent `message_id`; nothing outside one (the platform's own mail)."""
    tenant = current_tenant()
    if tenant is None:
        return
    try:
        with transaction.atomic():  # a failure here never breaks a caller's transaction
            MessageRoute.objects.get_or_create(
                provider=provider_name,
                message_id=message_id[:255],
                defaults={"schema_name": tenant.schema_name},
            )
            forget_old_routes()
    except Exception as error:  # the email went; only its events won't find the website
        logger.error("mail.route_failed provider=%s error=%s", provider_name, type(error).__name__)


@dataclass(frozen=True)
class OwnAccount(Routed):
    """The website's own account: from its address, and marked refused when it refuses."""

    account_id: int = 0
    from_email: str = ""

    @property
    def ref(self) -> str:  # a new connection is a new row, so a new ref
        return f"{self.provider.name}:own:{self.account_id}"

    def send(self, message: Message, *, wait: float, within: float) -> Sent:
        sent = super().send(
            replace(message, from_email=self._from(message)), wait=wait, within=within
        )
        if sent.outcome == "refused" and sent.error == "account":
            logger.warning("mail.own_account_refused provider=%s", self.provider.name)
            try:
                from .account import mark_refused

                with transaction.atomic():
                    mark_refused(self.account_id)
            except Exception as error:
                logger.error("mail.mark_failed error=%s", type(error).__name__)
        return sent

    def _from(self, message: Message) -> str:
        """The account's address, in the website's name: what its published texts call it, else
        its title. Never the name core gave: that is take.one's, or "… via take.one"."""
        tenant = current_tenant()
        name = ""
        try:
            name = site_details(tenant).name if tenant is not None else ""
        except Exception as error:
            logger.info("mail.no_name error=%s", type(error).__name__)
        name = _clean(name or getattr(tenant, "title", "") or "")
        # Written as core writes a client email's sender (notify.service._client_sender): the
        # name as it is, kept from breaking the address, never RFC 2047 encoded here.
        return f"{name} <{self.from_email}>" if name else self.from_email


def _clean(text: str) -> str:
    """One line of a name, without what would break the address around it."""
    return " ".join("".join(c for c in text if c.isprintable() and c not in '<>",').split())


class WebsiteSenders:
    def sender(self) -> Routed | None:
        try:
            own = self.own()
        except Exception as error:  # the platform's sender still goes
            logger.error("mail.own_failed error=%s", type(error).__name__)
            own = None
        return own or self.platform()

    def own(self) -> OwnAccount | None:
        """The website's own account, when its mail leaves through it now."""
        if current_tenant() is None:
            return None
        from .account import sending_account

        account = sending_account()
        if account is None:
            return None
        found = provider(account.provider)
        if found is None:
            return None
        try:
            key = secrets.open_sealed(account.sealed_key)
        except (secrets.CannotOpen, secrets.SecretsUnavailable) as error:
            logger.error("mail.key_unopened error=%s", type(error).__name__)
            return None
        return OwnAccount(found, key, account_id=account.pk, from_email=account.from_email)

    def platform(self) -> Routed | None:
        name = settings.TAKEONE_SENDER
        if name in ("", "smtp"):
            return None
        found = provider(name)
        if found is None or not settings.TAKEONE_SENDER_KEY:
            logger.warning("mail.no_sender name=%s", name[:40])
            return None
        return Routed(found, settings.TAKEONE_SENDER_KEY)


def forget_old_routes(now: float | None = None) -> int:
    """Every website's routes older than KEEP go: one indexed delete, made as a message is
    routed, at most once in FORGET_EVERY in a process (a module walks no websites, and has no
    sweep of the platform's). How many went."""
    now = time.monotonic() if now is None else now
    with _forgetting:
        if now - _forgotten["at"] < FORGET_EVERY:
            return 0
        _forgotten["at"] = now
    removed, _ = MessageRoute.objects.filter(created_at__lt=timezone.now() - KEEP).delete()
    return removed
