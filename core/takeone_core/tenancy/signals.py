from django.dispatch import Signal

# Sent by provision_tenant with `tenant`, inside tenant_context, after the schema's
# migrations. Receivers set up per-business rows and must be idempotent: a failed
# provisioning is finished by running it again, which sends the signal again.
tenant_schema_ready = Signal()

# Sent by delete_tenant with `tenant`, inside tenant_context, before anything is deleted: for
# what a receiver of tenant_deleted has to know and only the schema says.
tenant_deleting = Signal()

# Sent by delete_tenant with `tenant` (already deleted) and `media_prefix`
# ("t/<schema>/"); the media storage receiver deletes everything under the prefix.
tenant_deleted = Signal()
