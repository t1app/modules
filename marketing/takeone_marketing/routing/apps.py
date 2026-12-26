from django.apps import AppConfig


class MarketingRoutingConfig(AppConfig):
    name = "takeone_marketing.routing"
    label = "takeone_marketing_routing"
    verbose_name = "Marketing webhook routes"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.tenancy.signals import tenant_deleted

        tenant_deleted.connect(forget_website, dispatch_uid="takeone_marketing.forget_website")


def forget_website(sender, tenant, **kwargs) -> None:
    """tenant_deleted receiver: the website is gone, and so are its webhooks' routes."""
    from .models import HookRoute

    HookRoute.objects.filter(schema_name=tenant.schema_name).delete()
