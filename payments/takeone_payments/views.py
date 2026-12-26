"""The payments views outside the dashboard API, on the platform host (urls.py; on a
self-host, only the webhook, on its one website's host: webhook_urls.py):

- the return from the provider (`GET /app/payments/<provider>/return`): a signed-in
  person comes back with the connect state (state.py) and the provider's code. The state
  must be good, made for this provider and theirs, and they must still hold
  payments.manage on its website; then the account is fetched and connected there, and
  they go to Payments in the website's settings with `connected=1`, `error=cancelled`
  (they said no at the provider) or `error=connect`, whose notice shows there.
  A state that isn't good sends them to `/app/?error=connect`. Nothing they sent is
  echoed.
- the webhook (`POST /payments/<provider>/webhook`): no CSRF (the signature is the
  authority), on the gate's public paths. A body over MAX_BODY is 413, a bad signature
  400, an event not used 200; otherwise it is routed to its website
  (service.website_for: unknown, 200 and logged) and recorded there (an error, 500, so
  the provider sends it again)."""

from __future__ import annotations

import logging

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from takeone_core.capabilities import person
from takeone_core.contracts.platform import dashboard_link, settings_page
from takeone_core.tenancy.context import tenant_context
from takeone_core.tenancy.models import PUBLIC_SCHEMA, Tenant

from . import service
from .capabilities import MANAGE
from .providers import providers
from .providers.base import BadSignature, PaymentProvider
from .state import BadState, read_state

logger = logging.getLogger("takeone.payments")

MAX_BODY = 1024 * 1024  # a provider's event is a few kilobytes
MAX_CODE = 255
NOT_CONNECTED = "/app/?error=connect"
CANCELLED = "access_denied"  # the OAuth error for "the person said no"


def _offered(key: str) -> PaymentProvider:
    found = providers().get(key)
    if found is None:
        raise Http404
    return found


def _website(schema: str) -> Tenant | None:
    websites = Tenant.objects.filter(status=Tenant.Status.ACTIVE)
    if settings.TAKEONE_TENANCY == "single":
        return websites.first()
    return websites.filter(schema_name=schema).exclude(schema_name=PUBLIC_SCHEMA).first()


def _payments_settings(tenant: Tenant, **answer: object) -> HttpResponseRedirect:
    page = settings_page("payments", **answer)
    return HttpResponseRedirect(dashboard_link(tenant, page, same_host=True))


@login_required
@require_GET
def connect_return(request, provider: str):
    offered = _offered(provider)
    try:
        schema, user_id, made_for = read_state(request.GET.get("state", ""))
    except BadState:
        return HttpResponseRedirect(NOT_CONNECTED)
    tenant = _website(schema)
    if (
        tenant is None
        or made_for != provider
        or user_id != request.user.id
        or MANAGE not in person(request.user.id, tenant).capabilities
    ):
        return HttpResponseRedirect(NOT_CONNECTED)
    if "error" in request.GET:
        said_no = request.GET.get("error") == CANCELLED
        return _payments_settings(tenant, error="cancelled" if said_no else "connect")
    code = request.GET.get("code", "")
    if not code or len(code) > MAX_CODE:
        return _payments_settings(tenant, error="connect")
    try:
        with tenant_context(tenant):
            account_id, status = offered.finish_connect(code)
            service.connect_account(provider, account_id, status)
    except Exception as error:  # what it says may carry keys: only its kind is logged
        logger.warning(
            "payments.connect_failed provider=%s error=%s", provider, type(error).__name__
        )
        return _payments_settings(tenant, error="connect")
    return _payments_settings(tenant, connected=1)


def _declared_length(request) -> int:
    try:
        return int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return 0


@csrf_exempt
@require_POST
def webhook(request, provider: str):
    offered = _offered(provider)
    if not offered.configured():
        raise Http404
    if _declared_length(request) > MAX_BODY:
        return HttpResponse(status=413)
    body = request.body
    if len(body) > MAX_BODY:
        return HttpResponse(status=413)
    try:
        event = offered.parse_webhook(body, request.headers)
    except (BadSignature, KeyError, ValueError):
        return HttpResponse(status=400)
    if event is None:
        return HttpResponse(status=200)
    tenant = service.website_for(provider, event)
    if tenant is None:
        logger.info(
            "payments.webhook_unrouted provider=%s kind=%s event=%s",
            provider,
            event.kind,
            event.event_id,
        )
        return HttpResponse(status=200)
    try:
        with tenant_context(tenant):
            service.record_event(provider, event)
    except Exception:
        logger.exception(
            "payments.webhook_failed provider=%s kind=%s event=%s",
            provider,
            event.kind,
            event.event_id,
        )
        return HttpResponse(status=500)
    return HttpResponse(status=200)
