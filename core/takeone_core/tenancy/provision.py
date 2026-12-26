"""Create and drop business schemas. Platform code only; never exposed to owners."""

import logging
from contextlib import contextmanager

from django.conf import settings
from django.core.cache import caches
from django.core.management import call_command
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connection, connections, transaction
from django_tenants.utils import schema_exists

from .context import tenant_context
from .models import Tenant, Visit
from .signals import tenant_deleted, tenant_deleting, tenant_schema_ready

__all__ = ["delete_tenant", "provision_tenant", "tenant_deleted", "tenant_schema_ready"]


logger = logging.getLogger("takeone.tenancy")


def _multi() -> bool:
    return settings.TAKEONE_TENANCY == "multi"


# Namespace for pg_advisory_lock(int, int); the second key is the tenant pk.
_PROVISION_LOCK = 0x7A4E01


@contextmanager
def _provision_lock(tenant: Tenant):
    """One provisioning run per tenant at a time (session-level advisory lock).

    Held on its own connection: migrate_schemas closes the main connection after
    migrating, which would release a lock taken there. Closing ours releases it,
    also when the process dies.
    """
    lock_connection = connections.create_connection(DEFAULT_DB_ALIAS)
    try:
        with lock_connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s, %s)", [_PROVISION_LOCK, tenant.pk % 2**31])
        yield
    finally:
        lock_connection.close()


def provision_tenant(tenant: Tenant) -> None:
    """Create the tenant's schema, migrate it, send tenant_schema_ready, activate.

    Idempotent: re-running after a crash creates nothing twice and runs whatever
    migrations and receivers did not finish. Concurrent runs for the same tenant
    (a double submit, a re-deferred job) are serialized by an advisory lock, in both
    modes; a run that finds the tenant no longer provisioning does nothing.
    Single mode has no schema to create.
    """
    if tenant.is_public:
        raise ValueError("The public tenant is not provisioned.")
    if _multi():
        connection.set_schema_to_public()
    with _provision_lock(tenant):
        tenant.refresh_from_db(fields=["status"])
        if tenant.status != Tenant.Status.PROVISIONING:
            return
        _provision(tenant)


def _provision(tenant: Tenant) -> None:
    if _multi():
        connection.set_schema_to_public()
        try:
            _immediate_constraints_in_outer_transaction()
            if schema_exists(tenant.schema_name):
                # A crashed earlier run: finish its migrations. The row already
                # exists, so this never adopts another tenant's schema (the
                # reject-existing check runs when the row is inserted).
                call_command(
                    "migrate_schemas",
                    tenant=True,
                    schema_name=tenant.schema_name,
                    interactive=False,
                    verbosity=0,
                )
            else:
                tenant.create_schema(sync_schema=True, verbosity=0)  # CREATE SCHEMA + migrate
        finally:
            connection.set_schema_to_public()

    try:
        with transaction.atomic(), tenant_context(tenant):
            tenant_schema_ready.send(sender=Tenant, tenant=tenant)
    finally:
        if _multi():
            connection.set_schema_to_public()

    tenant.status = Tenant.Status.ACTIVE
    tenant.save(update_fields=["status"])


def _immediate_constraints_in_outer_transaction() -> None:
    """Let a whole schema's migrations run inside one outer transaction (tests).

    Normally each migration commits on its own (the worker provisions outside any
    transaction). Inside an outer transaction, rows inserted by data migrations
    leave deferred FK checks pending, and a later ALTER TABLE in the same
    transaction fails with "pending trigger events". Checking FKs immediately keeps
    nothing pending; Django's FKs are DEFERRABLE, so this changes no outcome, only
    when the check runs. It lasts until that outer transaction ends.
    """
    if connection.in_atomic_block:
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def delete_tenant(tenant: Tenant) -> None:
    """Delete the tenant row, drop its schema, delete the visits it asked for and signal
    its media prefix for deletion."""
    if tenant.is_public:
        raise ValueError("The public tenant can't be deleted.")
    _tell_deleting(tenant)
    if _multi():
        connection.set_schema_to_public()
    schema_name = tenant.schema_name
    # force_drop drops this schema only; Tenant.auto_drop_schema stays False.
    tenant.delete(force_drop=True)
    # After the drop, which waits for whoever is still asking for one.
    Visit.objects.filter(schema_name=schema_name).delete()
    _forget_cached()
    tenant_deleted.send(sender=Tenant, tenant=tenant, media_prefix=f"t/{schema_name}/")


def _tell_deleting(tenant: Tenant) -> None:
    """Signal tenant_deleting, unless the schema isn't there or was never finished."""
    try:
        with transaction.atomic(), tenant_context(tenant):
            tenant_deleting.send(sender=Tenant, tenant=tenant)
    except DatabaseError:
        logger.warning("tenancy.deleting_an_unfinished_schema", exc_info=True)


def _forget_cached() -> None:
    """Drop cached values (anything keyed by schema) so a business
    registered later under the same slug, and so the same schema name, never sees the
    old one's. Cache keys are prefixed with the schema name (django_tenants.cache),
    but the configured backends can't delete by prefix, so every cache is cleared:
    deleting a business is rare, and a cold cache only costs a few lookups."""
    for cache in caches.all():
        cache.clear()
