from django.db import connection
from django.http import Http404
from django_tenants.middleware.main import TenantMainMiddleware

from .models import Tenant
from .resolve import normalize_host


class TakeoneTenantMiddleware(TenantMainMiddleware):
    """Pick the schema from the Host header (multi mode).

    The Domain table is the allowlist: unknown hosts, `www.<slug>.<base>` and reserved
    names have no row and get 404. Hosts outside ALLOWED_HOSTS raise DisallowedHost in
    get_host(), which django-tenants turns into 404 as well.
    """

    @staticmethod
    def hostname_from_request(request):
        return normalize_host(request.get_host())

    def process_request(self, request):
        response = super().process_request(request)
        if response is not None:
            return response
        tenant = request.tenant
        if not tenant.is_public and tenant.status != Tenant.Status.ACTIVE:
            connection.set_schema_to_public()
            return self.tenant_unavailable(request, tenant)
        return None

    def tenant_unavailable(self, request, tenant):
        """Non-active tenants: "Coming soon" while provisioning, 404 otherwise.

        The connection is on public here (request.tenant is still the inactive
        tenant), so this must not touch tenant-schema tables.
        """
        if tenant.status == Tenant.Status.PROVISIONING:
            from takeone_core.themes.serve import coming_soon_response

            return coming_soon_response()
        raise Http404("Site not available")


class SingleTenantMiddleware:
    """Single (self-host) mode: every request belongs to the one Tenant row."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.tenant = Tenant.objects.get()
        return self.get_response(request)
