from django.apps import AppConfig


class PaymentsRoutingConfig(AppConfig):
    name = "takeone_payments.routing"
    label = "takeone_payments_routing"
    verbose_name = "Payment account routes"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.tenancy.signals import tenant_deleted

        tenant_deleted.connect(forget_website, dispatch_uid="takeone_payments.forget_website")


def forget_website(sender, tenant, **kwargs) -> None:
    """tenant_deleted receiver: the website's schema is gone, so are its routes (its
    accounts may connect to another website; a new one with the same schema name never
    inherits them)."""
    from .models import AccountRoute

    AccountRoute.objects.filter(schema_name=tenant.schema_name).delete()
