"""The only sanctioned way for module code to read or switch the current business."""

from contextlib import contextmanager

from django.conf import settings
from django.db import connection
from django_tenants.utils import tenant_context as _schema_tenant_context

from .models import Tenant


def _single() -> bool:
    return settings.TAKEONE_TENANCY == "single"


def current_tenant() -> Tenant | None:
    """The active business; None on the platform (public schema)."""
    if _single():
        return Tenant.objects.get()
    tenant = getattr(connection, "tenant", None)
    if tenant is None or tenant.schema_name == "public":
        return None
    return tenant


@contextmanager
def tenant_context(tenant: Tenant):
    """Run the block inside `tenant`'s schema (a no-op in single mode)."""
    if _single():
        yield
        return
    with _schema_tenant_context(tenant):
        yield
