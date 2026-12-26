"""The payments rules: core's payments contract (`PaymentsService`, registered in
apps.ready), recording the providers' events, and connecting accounts.

Everything here runs inside the website (its schema); the routes (routing.models) are
public rows written from there. A provider event is handled once (PaymentEvent), and a
payment's state only moves forward:

    open -> paid | failed | expired;   expired -> paid;
    paid -> partially_refunded -> refunded  (by the refunded total, never back)

A lost dispute gave the buyer the money back, so it is over and counts as a refund of its
amount, on top of what was refunded before.

Each change of state (and a dispute opening or closing) is delivered once to the module
that asked for the payment (takeone_core.contracts.payments.deliver), in the same transaction. Its
amount: for "paid", what the provider reports as paid; for refunds, the refunded total;
otherwise the payment's amount."""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.modules import is_enabled
from takeone_core.contracts.payments import (
    Collection,
    PaymentNotStarted,
    PaymentOutcome,
    PaymentRequest,
    PaymentsUnavailable,
    deliver,
    readiness_changed,
)
from takeone_core.refusals import Refused as CoreRefused
from takeone_core.rows import PER_PAGE, page_at
from takeone_core.tenancy.context import current_tenant, tenant_context
from takeone_core.tenancy.models import PUBLIC_SCHEMA, Tenant

from .capabilities import VIEW
from .models import Payment, PaymentEvent, ProviderAccount
from .providers import provider, providers
from .providers.base import AccountStatus, PaymentProvider, ProviderEvent
from .routing.models import AccountRoute
from .state import make_state

logger = logging.getLogger("takeone.payments")

MODULE = "payments"
ACCOUNT_IN_USE = "This account is already connected to another website."
NO_PROVIDER = "This server doesn't offer that payment provider."
NOT_SET_UP = "{title} isn't set up on this server."
OWN_KEY = "This server takes payments with its own {title} key: there is nothing to connect."
NO_PAYMENT = "This payment doesn't exist (it may have been deleted)."
NOT_CONNECTED = "not_connected"
DISPUTED = "disputed"  # beside the states, what a payment is while a dispute is open
ACCOUNT_KINDS = frozenset({"account_updated", "account_disconnected"})
BY_CHECKOUT = frozenset({"paid", "failed", "expired"})  # found by provider_ref
# A payment's state -> the states an event may move it to.
FORWARD = {
    "open": {"paid", "failed", "expired"},
    "expired": {"paid"},
    "paid": {"partially_refunded", "refunded"},
    "partially_refunded": {"partially_refunded", "refunded"},
}
REFUNDABLE = frozenset({"paid", "partially_refunded"})
STATUS_EVERY = timedelta(minutes=1)  # an account's state is asked at most this often


class Refused(CoreRefused):
    STATUS = {"account_in_use": 409}


def new_payment_id() -> str:
    return "pay_" + secrets.token_urlsafe(16)


def _live_account(key: str) -> ProviderAccount | None:
    return ProviderAccount.objects.filter(provider=key).exclude(state="disconnected").first()


def _collector() -> tuple[PaymentProvider, str] | None:
    """The provider that collects, with the account it collects for: the first one in
    own-key mode that is configured ("" for its account), or with a ready account."""
    for key, offered in providers().items():
        if offered.own_key_mode():
            if offered.configured():
                return offered, ""
            continue
        account = _live_account(key)
        if account is not None and account.state == ProviderAccount.State.READY:
            return offered, account.account_id
    return None


class PaymentsService:
    """takeone_core.contracts.payments.PaymentsImpl: called inside the website."""

    def ready(self) -> bool:
        return is_enabled(MODULE) and _collector() is not None

    def collect(self, request: PaymentRequest) -> Collection:
        collector = _collector() if is_enabled(MODULE) else None
        if collector is None:
            raise PaymentsUnavailable()
        offered, account_id = collector
        payment = Payment.objects.create(
            id=new_payment_id(),
            provider=offered.key,
            module=request.module,
            ref=request.ref,
            label=request.label,
            amount_minor=sum(line.quantity * line.unit_minor for line in request.lines),
            currency=request.currency,
        )
        try:
            redirect_url, provider_ref = offered.start(account_id, payment.id, request)
        except Exception as error:
            Payment.objects.filter(id=payment.id).update(state=Payment.State.FAILED)
            # The kind and the provider's code only: its message may carry the buyer's.
            logger.warning(
                "payments.start_failed provider=%s payment=%s error=%s code=%s",
                offered.key,
                payment.id,
                type(error).__name__,
                getattr(error, "code", None),
            )
            raise PaymentNotStarted() from error
        payment.provider_ref = provider_ref
        payment.save(update_fields=["provider_ref", "updated_at"])
        return Collection(payment.id, redirect_url)


def record_event(provider_key: str, event: ProviderEvent) -> None:
    """Handle one provider event, once (inside the website it routed to)."""
    if event.kind in ACCOUNT_KINDS and not event.account_id:
        # Own-key mode: the server's own account, which no website connected.
        logger.info("payments.account_event_ignored provider=%s kind=%s", provider_key, event.kind)
        return
    status = None
    if event.kind == "account_updated":  # asked before the transaction: it is a call out
        status = provider(provider_key).account_status(event.account_id)
    with transaction.atomic():
        try:
            with transaction.atomic():
                PaymentEvent.objects.create(
                    provider=provider_key, event_id=event.event_id, kind=event.kind
                )
        except IntegrityError:
            return  # seen before
        if event.kind in ACCOUNT_KINDS:
            _account_event(provider_key, event, status)
        else:
            _payment_event(provider_key, event)


def _account_event(key: str, event: ProviderEvent, status: AccountStatus | None) -> None:
    account = ProviderAccount.objects.filter(provider=key, account_id=event.account_id).first()
    if account is None or account.state == ProviderAccount.State.DISCONNECTED:
        logger.info("payments.account_event_ignored provider=%s kind=%s", key, event.kind)
        return
    now = timezone.now()
    if event.kind == "account_disconnected" or (
        status is not None and status.state == ProviderAccount.State.DISCONNECTED
    ):
        _mark_disconnected(account, now)
    elif status is not None:
        _update(account, status, now)


def _readiness_changed() -> None:
    readiness_changed.send(sender=MODULE)


def _update(account: ProviderAccount, status: AccountStatus, now) -> None:
    was_ready = account.state == ProviderAccount.State.READY
    account.state = status.state
    account.display_name = status.display_name
    account.dashboard_url = status.dashboard_url
    account.checked_at = now
    account.save(update_fields=["state", "display_name", "dashboard_url", "checked_at"])
    if was_ready != (account.state == ProviderAccount.State.READY):
        _readiness_changed()


def _payment_event(key: str, event: ProviderEvent) -> None:
    payments = Payment.objects.select_for_update().filter(provider=key)
    if event.kind in BY_CHECKOUT:
        found = payments.filter(provider_ref=event.provider_ref)
    else:
        found = payments.filter(provider_payment_ref=event.provider_payment_ref)
    ref = event.provider_ref if event.kind in BY_CHECKOUT else event.provider_payment_ref
    payment = found.first() if ref else None
    if payment is None:
        logger.warning("payments.unknown_payment provider=%s kind=%s", key, event.kind)
        return
    kinds = _apply(payment, key, event)
    if not kinds:
        return
    payment.save()
    for kind in kinds:
        if kind in ("refunded", "partially_refunded"):
            amount = payment.refunded_minor
        elif kind == "paid":
            amount = event.amount_minor  # what the provider says was paid, for the asker to check
        else:
            amount = payment.amount_minor
        deliver(
            PaymentOutcome(
                module=payment.module,
                ref=payment.ref,
                kind=kind,
                amount_minor=amount,
                currency=payment.currency,
                provider_url=payment.provider_url,
            )
        )


def _apply(payment: Payment, key: str, event: ProviderEvent) -> list:
    """Change `payment` for `event` (unsaved); the outcomes' kinds, none for no change."""
    if event.kind in ("disputed", "dispute_closed", "dispute_lost"):
        if payment.state not in (*REFUNDABLE, "refunded"):
            return []
        opened, was = event.kind == "disputed", payment.disputed
        payment.disputed = opened
        kinds = [] if was == opened else ["disputed" if opened else "dispute_closed"]
        if event.kind == "dispute_lost":
            kinds += _refund(payment, payment.refunded_minor + event.amount_minor)
        return kinds
    if event.kind == "refunded":
        return _refund(payment, event.amount_minor)
    if event.kind not in FORWARD.get(payment.state, ()):
        return []
    payment.state = event.kind
    if event.kind == "paid" and event.provider_payment_ref:
        payment.provider_payment_ref = event.provider_payment_ref
        payment.provider_url = provider(key).payment_url(
            event.account_id, event.provider_payment_ref
        )
    return [event.kind]


def _refund(payment: Payment, total: int) -> list:
    """`total` of the payment has gone back so far."""
    if payment.state not in REFUNDABLE or total <= payment.refunded_minor:
        return []
    payment.refunded_minor = min(total, payment.amount_minor)
    full = payment.refunded_minor >= payment.amount_minor
    payment.state = Payment.State.REFUNDED if full else Payment.State.PARTIALLY_REFUNDED
    return [payment.state]


def connect_account(provider_key: str, account_id: str, status: AccountStatus) -> ProviderAccount:
    """The website's account at `provider_key` is now `account_id` (a previous one is
    disconnected), routed to this website. An account another website has connected is
    refused (account_in_use): its events can reach one website only."""
    schema = current_tenant_schema()
    now = timezone.now()
    with transaction.atomic():
        taken = (
            AccountRoute.objects.filter(provider=provider_key, account_id=account_id, active=True)
            .exclude(schema_name=schema)
            .exists()
        )
        if taken:
            raise Refused("account_in_use", ACCOUNT_IN_USE)
        previous = _live_account(provider_key)
        if previous is not None and previous.account_id != account_id:
            _mark_disconnected(previous, now)
        account, _ = ProviderAccount.objects.update_or_create(
            provider=provider_key,
            account_id=account_id,
            defaults={
                "display_name": status.display_name,
                "dashboard_url": status.dashboard_url,
                "state": status.state,
                "connected_at": now,
                "disconnected_at": None,
                "checked_at": now,
            },
        )
        AccountRoute.objects.update_or_create(
            provider=provider_key,
            account_id=account_id,
            defaults={"schema_name": schema, "active": True},
        )
        _readiness_changed()
    return account


def disconnect_account(provider_key: str) -> None:
    """Disconnect the website's account at `provider_key` (at the provider first). Its
    route stays, inactive, so late events still find this website. When the provider
    can't be told, the account is forgotten here all the same (the owner can revoke
    the access in the provider's dashboard)."""
    account = _live_account(provider_key)
    if account is None:
        return
    try:
        provider(provider_key).disconnect(account.account_id)
    except Exception as error:  # what it says may carry keys: only its kind is logged
        logger.warning(
            "payments.disconnect_failed provider=%s error=%s",
            provider_key,
            type(error).__name__,
        )
    with transaction.atomic():
        _mark_disconnected(account, timezone.now())


def offered(provider_key: str) -> PaymentProvider:
    """The provider `provider_key` (Refused not_found if this server doesn't offer it)."""
    try:
        return provider(provider_key)
    except KeyError:
        raise Refused("not_found", NO_PROVIDER) from None


def overview() -> list[dict]:
    """Each provider this server offers, with the website's account there."""
    found = []
    for key, each in providers().items():
        own_key = each.own_key_mode()
        account = checked_account(key) if each.configured() and not own_key else None
        if own_key:
            state = ProviderAccount.State.READY.value
        else:
            state = account.state if account is not None else NOT_CONNECTED
        found.append(
            {
                "key": key,
                "title": each.title,
                "configured": each.configured(),
                "own_key_mode": own_key,
                "state": state,
                "display_name": account.display_name if account is not None else "",
                "dashboard_url": account.dashboard_url if account is not None else "",
            }
        )
    return found


def connect_url(provider_key: str, user_id: int) -> str:
    """Where the person `user_id` connects the website's account at `provider_key`."""
    each = offered(provider_key)
    if not each.configured():
        raise Refused("not_set_up", NOT_SET_UP.format(title=each.title))
    if each.own_key_mode():
        raise Refused("own_key", OWN_KEY.format(title=each.title))
    return each.connect_url(make_state(current_tenant_schema(), user_id, provider_key))


def checked_account(provider_key: str) -> ProviderAccount | None:
    """The website's live account at `provider_key`, its state asked of the provider
    if that was last done over STATUS_EVERY ago (a failed ask waits as long)."""
    account = _live_account(provider_key)
    now = timezone.now()
    if account is None or (account.checked_at and now - account.checked_at < STATUS_EVERY):
        return account
    try:
        status = provider(provider_key).account_status(account.account_id)
    except Exception as error:
        logger.warning(
            "payments.status_failed provider=%s error=%s", provider_key, type(error).__name__
        )
        ProviderAccount.objects.filter(pk=account.pk).update(checked_at=now)
        return account
    with transaction.atomic():
        if status.state == ProviderAccount.State.DISCONNECTED:
            _mark_disconnected(account, now)
            return None
        _update(account, status, now)
    return account


def list_payments(
    actor: Actor, *, status: str | None = None, page: int = 1, per_page: int = PER_PAGE
) -> tuple[list[Payment], int]:
    """One page of the website's payments, newest first, and how many there are. `status`: a
    payment's state, or DISPUTED; a disputed one has no other."""
    require(actor, VIEW)
    found = Payment.objects.order_by("-created_at", "-id")
    if status == DISPUTED:
        found = found.filter(disputed=True)
    elif status:
        found = found.filter(state=status, disputed=False)
    total = found.count()
    return list(found[page_at(page, per_page, total=total).rows]), total


def get_payment(actor: Actor, payment_id: str) -> Payment:
    require(actor, VIEW)
    payment = Payment.objects.filter(pk=payment_id).first()
    if payment is None:
        raise Refused("not_found", NO_PAYMENT)
    return payment


def website_for(provider_key: str, event: ProviderEvent) -> Tenant | None:
    """The website an event belongs to, None for none. Through its account's route (a
    disconnected account's still counts). Own-key mode has no accounts: a self-host's one
    website, or, on a multi-website server, the only active website with payments on
    (with more than one, nowhere: which of them the event is for can't be known)."""
    if provider(provider_key).own_key_mode():
        if settings.TAKEONE_TENANCY == "single":
            return Tenant.objects.get()
        return _only_website_taking_payments()
    route = AccountRoute.objects.filter(provider=provider_key, account_id=event.account_id).first()
    if route is None:
        return None
    if settings.TAKEONE_TENANCY == "single":
        return Tenant.objects.get()
    return Tenant.objects.filter(schema_name=route.schema_name).first()


def _only_website_taking_payments() -> Tenant | None:
    found = None
    active = Tenant.objects.filter(status=Tenant.Status.ACTIVE).exclude(schema_name=PUBLIC_SCHEMA)
    for tenant in list(active):
        with tenant_context(tenant):
            on = is_enabled(MODULE)
        if on:
            if found is not None:
                return None
            found = tenant
    return found


def _mark_disconnected(account: ProviderAccount, now) -> None:
    account.state = ProviderAccount.State.DISCONNECTED
    account.disconnected_at = now
    account.save(update_fields=["state", "disconnected_at"])
    AccountRoute.objects.filter(
        provider=account.provider,
        account_id=account.account_id,
        schema_name=current_tenant_schema(),
    ).update(active=False)
    _readiness_changed()


def current_tenant_schema() -> str:
    tenant = current_tenant()
    if tenant is None:
        raise RuntimeError("payments work inside a website")
    return tenant.schema_name
