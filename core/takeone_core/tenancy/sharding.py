"""The sharding rule (docs/decisions/tenancy-and-sharding.md): business tables never
point at public ones.

Each business schema is a Citus distributed schema, kept whole on one node; the public
schema's tables (users, the business list, the ledger) stay on the coordinator. A
database foreign key from a business table to a public table can't be enforced across
nodes, so Citus refuses it: a business table keeps a plain id instead (e.g.
sites.PublishRecord.user_id). Checked by tests/test_sharding_rule.py.
"""

from django.apps import apps


def _labels(app_names) -> set[str]:
    names = set(app_names)
    return {config.label for config in apps.get_app_configs() if config.name in names}


def cross_schema_relations(tenant_apps, shared_apps) -> list[str]:
    """Every relation (FK, one-to-one, many-to-many) from a model of `tenant_apps` to a
    model of an app that is only in `shared_apps`: ["app.Model.field -> app.Model"]."""
    tenant = _labels(tenant_apps)
    public_only = _labels(shared_apps) - tenant
    found = []
    for model in apps.get_models(include_auto_created=True):
        if model._meta.app_label not in tenant:
            continue
        for field in model._meta.get_fields(include_hidden=True):
            if not field.is_relation or field.auto_created and not field.concrete:
                continue  # reverse relations: another model's field
            target = field.related_model
            if target is None or target._meta.app_label not in public_only:
                continue
            found.append(f"{model._meta.label}.{field.name} -> {target._meta.label}")
    return sorted(found)
