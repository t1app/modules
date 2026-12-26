"""A provider's webhook (`POST /hooks/mail/<provider>/`): what became of the messages sent
through it (delivered, bounced, complained). No CSRF and no sign-in: the signature, checked
with `TAKEONE_SENDER_WEBHOOK_SECRET`, is the authority (docs/decisions/security.md); open while
the pre-launch gate is on (the manifest's `gate_public`).

Only the platform's sender has a webhook here: any other provider's address is a 404, and so is
the platform's without a secret. A body over MAX_BODY is 413, a bad signature 400. Each event
goes to the website its message was sent from (routing.models), and only there, to the module
that keeps the addresses (`contracts.notify.heard`); an event whose message has no route (too
old, or not ours) changes nothing. A failure there is 500, so the provider sends it again. A
call whose id was taken in within SEEN_FOR (twice the signature's five minutes) is 200 and
changes nothing: one caught and sent again counts once. No address, key or body is logged."""

from __future__ import annotations

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from takeone_core.contracts.notify import BadSignature, MailEvent, Unanswered, heard
from takeone_core.tenancy.context import tenant_context
from takeone_core.tenancy.models import Tenant

from .providers import provider
from .routing.models import MessageRoute, SeenEvent

logger = logging.getLogger("takeone.mail")

MAX_BODY = 256 * 1024  # an event is a few kilobytes
SEEN_FOR = timedelta(minutes=10)


def _first_time(provider_name: str, event_id: str) -> bool:
    """Whether the call `event_id` is new; it is kept as seen from now (and the old ones go)."""
    if not event_id:
        return True
    with transaction.atomic():
        SeenEvent.objects.filter(created_at__lt=timezone.now() - SEEN_FOR).delete()
        _, made = SeenEvent.objects.get_or_create(provider=provider_name, event_id=event_id[:255])
    return made


def _forget_seen(provider_name: str, event_id: str) -> None:
    """The call failed: it is new again for the provider's next try."""
    SeenEvent.objects.filter(provider=provider_name, event_id=event_id[:255]).delete()


def _declared_length(request) -> int:
    try:
        return int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return 0


def _website(provider_name: str, event: MailEvent) -> Tenant | None:
    route = MessageRoute.objects.filter(provider=provider_name, message_id=event.message_id).first()
    if route is None:
        return None
    if settings.TAKEONE_TENANCY == "single":
        return Tenant.objects.first()
    return Tenant.objects.filter(schema_name=route.schema_name).first()


@csrf_exempt
@require_POST
def webhook(request, provider: str):
    found = _offered(provider)
    if _declared_length(request) > MAX_BODY:
        return HttpResponse(status=413)
    body = request.body
    if len(body) > MAX_BODY:
        return HttpResponse(status=413)
    try:
        events = found.read_webhook(body, request.headers, settings.TAKEONE_SENDER_WEBHOOK_SECRET)
    except (BadSignature, KeyError, TypeError, ValueError):
        return HttpResponse(status=400)
    except Unanswered:  # the service's own part (a certificate, a subscription) didn't answer
        logger.warning("mail.webhook_unanswered provider=%s", found.name)
        return HttpResponse(status=503)
    call = events[0].event_id if events else ""
    if not _first_time(found.name, call):
        logger.info("mail.webhook_again provider=%s", found.name)
        return HttpResponse(status=200)
    for event in events:
        tenant = _website(found.name, event)
        if tenant is None:
            logger.info("mail.webhook_unrouted provider=%s kind=%s", found.name, event.kind)
            continue
        try:
            with tenant_context(tenant):
                heard(event)
        except Exception as error:
            logger.error(
                "mail.webhook_failed provider=%s kind=%s tenant=%s error=%s",
                found.name,
                event.kind,
                tenant.schema_name,
                type(error).__name__,
            )
            _forget_seen(found.name, call)
            return HttpResponse(status=500)
    return HttpResponse(status=200)


def _offered(name: str):
    """The provider of `name` when it is the platform's sender and its webhook has a secret."""
    found = provider(name)
    if (
        found is None
        or settings.TAKEONE_SENDER != name
        or not settings.TAKEONE_SENDER_WEBHOOK_SECRET
    ):
        raise Http404
    return found
