"""The marketing views outside the dashboard API (urls.py on the platform's host; on a
self-host only the webhook, on its one website's host: hook_urls.py):

- **the return from the app** (`GET /app/marketing/<app>/return`): a signed-in person comes
  back with the connect state (state.py) and the app's code; one not signed in is sent to sign
  in first, the code and the state left out of where they come back to. The state must be
  good, made for this app and theirs, and they must still hold marketing.manage on its
  website, as a person; then the account is fetched and connected there, and they go to
  Marketing in the website's settings with `connected=1`, `error=cancelled` (they said no at
  the app) or `error=connect`. A state that isn't good sends them to `/app/?error=connect`.
  Nothing they sent is echoed.
- **the webhook** (`/hooks/marketing/<app>/?key=<secret>`): no sign-in and no CSRF.
  Mailchimp's webhooks carry no signature, so the authority is a random secret of 32 bytes in
  the address, one for each website, made when the webhook is registered: only its SHA-256 is
  kept (routing.models.HookRoute), looked up by it and compared in constant time, so the table
  opens nothing. It rides in the query as `key`, which the access log writes as "-"
  (hub/access_log.py), and Django's log of a refused request names the path alone. A GET (the
  app's check of the address) is 200 for a known secret; a POST's form (at most MAX_BODY) goes
  to the website the secret is for, and only there (service.heard). An unknown secret or app is
  404 and changes nothing; a form that isn't the app's is 400; a failure there is 500, so the
  app sends it again. Open while the pre-launch gate is on (the manifest's `gate_public`). No
  secret, address or body is logged.
"""

from __future__ import annotations

import hmac
import json
import logging

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import Http404, HttpResponse, HttpResponseRedirect, QueryDict
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods
from takeone_core.capabilities import person
from takeone_core.contracts.platform import dashboard_link, settings_page
from takeone_core.tenancy.context import tenant_context
from takeone_core.tenancy.models import PUBLIC_SCHEMA, Tenant

from . import service
from .capabilities import MANAGE
from .providers import provider
from .routing.models import HookRoute
from .state import BadState, read_state

logger = logging.getLogger("takeone.marketing")

MAX_BODY = 64 * 1024  # a webhook's form is a few hundred bytes
MAX_CODE = 255
MAX_SECRET = 100
NOT_CONNECTED = "/app/?error=connect"
CANCELLED = "access_denied"  # the OAuth error for "the person said no"


def _offered(name: str):
    found = provider(name)
    if found is None:
        raise Http404
    return found


def _website(schema: str) -> Tenant | None:
    websites = Tenant.objects.filter(status=Tenant.Status.ACTIVE)
    if settings.TAKEONE_TENANCY == "single":
        return websites.first()
    return websites.filter(schema_name=schema).exclude(schema_name=PUBLIC_SCHEMA).first()


def _marketing_settings(tenant: Tenant, **answer: object) -> HttpResponseRedirect:
    page = settings_page("marketing", **answer)
    return HttpResponseRedirect(dashboard_link(tenant, page, same_host=True))


@require_GET
def connect_return(request, provider: str):
    if not request.user.is_authenticated:  # to sign in, without the code and the state
        return redirect_to_login(request.path)
    app = _offered(provider)
    try:
        schema, user_id, made_for, verifier = read_state(request.GET.get("state", ""))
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
        return _marketing_settings(tenant, error="cancelled" if said_no else "connect")
    code = request.GET.get("code", "")
    if not code or len(code) > MAX_CODE:
        return _marketing_settings(tenant, error="connect")
    try:
        account = app.finish_connect(code, service.return_url(provider), verifier)
        with tenant_context(tenant):
            service.connect_account(provider, account)
    except Exception as error:  # what it says may carry the token: only its kind is logged
        logger.warning("marketing.connect_failed app=%s error=%s", provider, type(error).__name__)
        return _marketing_settings(tenant, error="connect")
    return _marketing_settings(tenant, connected=1)


def _declared_length(request) -> int:
    try:
        return int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return 0


def _data(app, request) -> dict:
    """The call's form or JSON object, as the app says it posts (`webhook_body`), else as the
    call's Content-Type says."""
    kind = getattr(app, "webhook_body", "")
    if not kind:
        json_type = request.content_type in ("application/json", "application/vnd.api+json")
        kind = "json" if json_type else "form"
    if kind == "json":
        found = json.loads(request.body or b"null")
        if not isinstance(found, dict):
            raise ValueError("not an object")
        return found
    form = QueryDict(request.body.decode("utf-8"), encoding="utf-8")
    return {key: form.get(key) for key in list(form.keys())[:100]}


def _route(name: str, secret: str) -> HookRoute | None:
    if not 20 <= len(secret) <= MAX_SECRET:
        return None
    digest = service.digest(secret)
    found = HookRoute.objects.filter(provider=name, digest=digest).first()
    if found is None or not hmac.compare_digest(found.digest, digest):
        return None
    return found


@csrf_exempt
@require_http_methods(["GET", "POST"])
def webhook(request, provider: str):
    app = _offered(provider)
    route = _route(app.name, request.GET.get("key", ""))
    tenant = _website(route.schema_name) if route is not None else None
    if tenant is None:
        raise Http404
    if request.method == "GET":  # the app checks the address before it registers it
        return HttpResponse(status=200)
    if _declared_length(request) > MAX_BODY or len(request.body) > MAX_BODY:
        return HttpResponse(status=413)
    try:
        heard = app.read_webhook(
            _data(app, request),
            body=request.body,
            headers=request.headers,
            secret=request.GET.get("key", ""),
        )
    except (UnicodeDecodeError, ValueError, KeyError, TypeError):
        return HttpResponse(status=400)
    if heard is None:
        return HttpResponse(status=200)
    try:
        with tenant_context(tenant):
            service.heard(app.name, heard)
    except Exception as error:
        logger.error(
            "marketing.webhook_failed app=%s tenant=%s error=%s",
            app.name,
            tenant.schema_name,
            type(error).__name__,
        )
        return HttpResponse(status=500)
    return HttpResponse(status=200)
