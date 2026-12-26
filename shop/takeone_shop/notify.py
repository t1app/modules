"""The emails an order sends once it is paid, or placed on delivery, when its
transaction commits (orders.py):
the confirmation to the buyer and the new order to the website's owner.

Core sends them (`takeone_core.contracts.notify`), plain text, and tries again later when
the mail server can't take one. The buyer's replies go to the live website's contact email
when it has one, the owner's to the buyer. The owner is looked up when the email is sent, so
an order never points at a user (the sharding rule).

A failure here is logged (its kind only: a mail error's text may carry the buyer's
address), never raised: the order already stands.
"""

import logging

from django.template.loader import render_to_string
from django_countries import countries
from takeone_core.contracts import notify as emails
from takeone_core.contracts.platform import content_link, site_address, site_name
from takeone_core.money import format_amount
from takeone_core.tenancy.context import current_tenant, tenant_context

from .models import Order

logger = logging.getLogger("takeone.shop.notify")

BUYER_SUBJECT = "Your order {number} from {shop}"
OWNER_SUBJECT = "New order {number} on {address}"


def email_order(tenant, order_id: int) -> None:
    """Both emails for the order `order_id`, inside `tenant`'s schema (the
    on_commit callback may run after the request has left it)."""
    with tenant_context(tenant):
        email_buyer(order_id)
        email_owner(order_id)


def email_buyer(order_id: int) -> None:
    """The order's confirmation to the buyer. Never raises: any failure is logged."""
    _safely("email_buyer", _email_buyer, order_id)


def email_owner(order_id: int) -> None:
    """The new order to the website's owner. Never raises: any failure is logged."""
    _safely("email_owner", _email_owner, order_id)


def _safely(name: str, send, order_id: int) -> None:
    tenant = current_tenant()
    try:
        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            logger.warning("shop.%s order=%s is gone tenant=%s", name, order_id, tenant)
            return
        send(tenant, order)
    except Exception as error:  # its text may carry the buyer's address: only its kind
        logger.error(
            "shop.%s failed tenant=%s order=%s error=%s",
            name,
            tenant,
            order_id,
            type(error).__name__,
        )


def _context(tenant, order: Order) -> dict:
    def money(minor: int) -> str:
        return f"{format_amount(minor, order.currency)} {order.currency}"

    return {
        "shop": site_name(tenant),
        "address": _address(tenant),
        "order": order,
        "country": countries.name(order.country) or order.country,
        "total": money(order.total_minor),
        "on_delivery": order.payment_method == Order.PaymentMethod.DELIVERY,
        "lines": [
            {
                "name": line.name,
                "options": ", ".join(line.options),
                "quantity": line.quantity,
                "amount": money(line.unit_minor * line.quantity),
            }
            for line in order.lines.all()
        ],
    }


def _address(tenant) -> str:
    return site_address(tenant) or tenant.display_name  # a self-host may have none


def _email_buyer(tenant, order: Order) -> None:
    emails.email_visitor(
        order.email,
        BUYER_SUBJECT.format(number=order.number, shop=site_name(tenant)),
        render_to_string("takeone_shop/order_buyer.txt", _context(tenant, order)),
    )


def _email_owner(tenant, order: Order) -> None:
    link = content_link("shop", "orders", str(order.number))
    emails.email_owner(
        OWNER_SUBJECT.format(number=order.number, address=_address(tenant)),
        render_to_string("takeone_shop/order_owner.txt", {**_context(tenant, order), "link": link}),
        reply_to=order.email,
    )
