"""Stripe: an owner's existing (Standard) account connects through Connect OAuth, buyers
pay through a Checkout Session created on that account (a direct charge, no platform
fee), and its events arrive on one webhook for connected accounts.

Own-key mode (a self-host with no Connect client id): the server's own Stripe account
collects, with no `Stripe-Account` header. Every call builds a `StripeClient` from the
settings (never the global `stripe.api_key`); `TAKEONE_STRIPE_HTTP_CLIENT` names the HTTP
client it uses (empty: Stripe's own)."""

from __future__ import annotations

import secrets
import string
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

import stripe
from django.conf import settings
from django.utils.module_loading import import_string
from takeone_core.contracts.payments import Address, PaymentRequest

from .providers.base import AccountStatus, BadSignature, ProviderEvent

CONNECT_AUTHORIZE = "https://connect.stripe.com/oauth/authorize"
DASHBOARD = "https://dashboard.stripe.com/"
RETURN_PATH = "/app/payments/stripe/return"
# Stripe takes an expiry 30 minutes to 24 hours after it creates the session, on its
# clock; a minute's margin on both ends keeps request latency and clock skew from
# putting us outside (to confirm on the sandbox: deploy/SETUP.md).
SESSION_MARGIN_S = 60
MIN_SESSION_S = 30 * 60 + SESSION_MARGIN_S
MAX_SESSION_S = 24 * 60 * 60 - SESSION_MARGIN_S
LIVE_KEYS = ("sk_live_", "rk_live_")
CHECKOUT_PAID = frozenset(
    {"checkout.session.completed", "checkout.session.async_payment_succeeded"}
)
BY_CHECKOUT = {
    "checkout.session.async_payment_failed": "failed",
    "checkout.session.expired": "expired",
}
BY_PAYMENT = {"charge.dispute.created": "disputed", "charge.dispute.closed": "dispute_closed"}
BY_ACCOUNT = {
    "account.updated": "account_updated",
    "account.application.deauthorized": "account_disconnected",
}


def _client() -> stripe.StripeClient:
    path = settings.TAKEONE_STRIPE_HTTP_CLIENT
    return stripe.StripeClient(
        settings.SHOP_STRIPE_SECRET_KEY, http_client=import_string(path)() if path else None
    )


def _platform_url(path: str) -> str:
    scheme = "http" if settings.DEBUG else "https"
    return f"{scheme}://{settings.TAKEONE_PLATFORM_HOSTS[0]}{path}"


def _id(value: Any) -> str:
    """An object's id, whether Stripe sent the id or the object."""
    if isinstance(value, Mapping):
        value = value.get("id")
    return value or ""


def _integration_identifier() -> str:
    return "takeone-" + "".join(secrets.choice(string.ascii_letters) for _ in range(8))


def _shipping(address: Address) -> dict[str, Any]:
    """`payment_intent_data.shipping`: shown on the payment; blank fields left out."""
    fields = {
        "line1": address.line1,
        "line2": address.line2,
        "city": address.city,
        "postal_code": address.postal_code,
        "state": address.region,
        "country": address.country,
    }
    shipping: dict[str, Any] = {
        "name": address.name,
        "address": {key: value for key, value in fields.items() if value},
    }
    if address.phone:
        shipping["phone"] = address.phone
    return shipping


class StripeProvider:
    key = "stripe"
    title = "Stripe"

    def configured(self) -> bool:
        return bool(settings.SHOP_STRIPE_SECRET_KEY and settings.SHOP_STRIPE_WEBHOOK_SECRET)

    def own_key_mode(self) -> bool:
        return self.configured() and not settings.SHOP_STRIPE_CONNECT_CLIENT_ID

    def connect_url(self, state: str) -> str:
        query = urlencode(
            [
                ("response_type", "code"),
                ("client_id", settings.SHOP_STRIPE_CONNECT_CLIENT_ID),
                ("scope", "read_write"),
                ("state", state),
                ("redirect_uri", _platform_url(RETURN_PATH)),
            ]
        )
        return f"{CONNECT_AUTHORIZE}?{query}"

    def finish_connect(self, code: str) -> tuple[str, AccountStatus]:
        """The connected account's id and status. Stripe's answer also carries tokens;
        only the account id is kept (calls go with the `Stripe-Account` header)."""
        token = _client().oauth.token({"grant_type": "authorization_code", "code": code})
        account_id = str(token["stripe_user_id"])
        return account_id, self.account_status(account_id)

    def account_status(self, account_id: str) -> AccountStatus:
        found = _client().v1.accounts.retrieve(account_id).to_dict()
        requirements = found.get("requirements") or {}
        if found.get("charges_enabled"):
            state = "ready"
        elif requirements.get("disabled_reason") and found.get("details_submitted"):
            state = "restricted"
        else:
            state = "needs_details"
        dashboard = (found.get("settings") or {}).get("dashboard") or {}
        name = (
            dashboard.get("display_name")
            or (found.get("business_profile") or {}).get("name")
            or found.get("email")
            or ""
        )
        return AccountStatus(state, name, DASHBOARD)

    def disconnect(self, account_id: str) -> None:
        """Revoke the platform's access; an account already gone is fine."""
        try:
            _client().oauth.deauthorize(
                {
                    "client_id": settings.SHOP_STRIPE_CONNECT_CLIENT_ID,
                    "stripe_user_id": account_id,
                }
            )
        except stripe.oauth_error.InvalidClientError as error:
            # Stripe uses invalid_client for "not connected" as well as for a wrong
            # client id or key; only the first means it is already done.
            if "not connected" not in (error.user_message or ""):
                raise

    def start(self, account_id: str, payment_id: str, request: PaymentRequest) -> tuple[str, str]:
        """A Checkout Session on the account (own-key mode: the server's own): its URL
        and id. The payment id is the idempotency key, so a retry makes no second one."""
        params: dict[str, Any] = {
            "mode": "payment",
            "line_items": [
                {
                    "price_data": {
                        "currency": request.currency.lower(),
                        "unit_amount": line.unit_minor,
                        "product_data": {"name": line.name},
                    },
                    "quantity": line.quantity,
                }
                for line in request.lines
            ],
            "client_reference_id": payment_id,
            "metadata": {"module": request.module, "ref": request.ref, "payment_id": payment_id},
            "expires_at": int(time.time())
            + min(max(MIN_SESSION_S, request.expires_minutes * 60), MAX_SESSION_S),
            "success_url": request.success_url,
            "cancel_url": request.cancel_url,
            "integration_identifier": _integration_identifier(),
        }
        if request.buyer_email:
            params["customer_email"] = request.buyer_email
        if request.shipping is not None:
            params["payment_intent_data"] = {"shipping": _shipping(request.shipping)}
        options: dict[str, Any] = {"idempotency_key": payment_id}
        if not self.own_key_mode():
            options["stripe_account"] = account_id
        session = _client().v1.checkout.sessions.create(params, options)  # type: ignore[arg-type]
        return str(session.url), str(session.id)

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> ProviderEvent | None:
        signature = next(
            (value for name, value in headers.items() if name.lower() == "stripe-signature"),
            None,
        )
        try:
            verified = stripe.Webhook.construct_event(
                body, signature, settings.SHOP_STRIPE_WEBHOOK_SECRET
            )
        except stripe.SignatureVerificationError:
            raise BadSignature() from None
        event = verified.to_dict()
        live = settings.SHOP_STRIPE_SECRET_KEY.startswith(LIVE_KEYS)
        if bool(event.get("livemode")) != live:
            return None
        kind = event.get("type")
        obj = (event.get("data") or {}).get("object") or {}
        common = {
            "event_id": str(event["id"]),
            "account_id": "" if self.own_key_mode() else (event.get("account") or ""),
        }
        if kind in CHECKOUT_PAID:
            if obj.get("payment_status") != "paid":
                return None
            return ProviderEvent(
                **common,
                kind="paid",
                provider_ref=_id(obj),
                provider_payment_ref=_id(obj.get("payment_intent")),
                amount_minor=int(obj.get("amount_total") or 0),
            )
        if kind in BY_CHECKOUT:
            return ProviderEvent(**common, kind=BY_CHECKOUT[kind], provider_ref=_id(obj))
        if kind == "charge.refunded":
            return ProviderEvent(
                **common,
                kind="refunded",
                provider_payment_ref=_id(obj.get("payment_intent")),
                amount_minor=int(obj.get("amount_refunded") or 0),
            )
        if kind == "charge.dispute.closed" and obj.get("status") == "lost":
            return ProviderEvent(  # no charge.refunded comes for it
                **common,
                kind="dispute_lost",
                provider_payment_ref=_id(obj.get("payment_intent")),
                amount_minor=int(obj.get("amount") or 0),
            )
        if kind in BY_PAYMENT:
            return ProviderEvent(
                **common, kind=BY_PAYMENT[kind], provider_payment_ref=_id(obj.get("payment_intent"))
            )
        if kind in BY_ACCOUNT:
            return ProviderEvent(**common, kind=BY_ACCOUNT[kind])
        return None

    def payment_url(self, account_id: str, provider_payment_ref: str) -> str:
        return f"{DASHBOARD}payments/{provider_payment_ref}"
