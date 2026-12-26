from django.apps import AppConfig


class MailRoutingConfig(AppConfig):
    name = "takeone_mail.routing"
    label = "takeone_mail_routing"
    verbose_name = "Mail message routes"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.tenancy.signals import tenant_deleted

        tenant_deleted.connect(forget_website, dispatch_uid="takeone_mail.forget_website")


def forget_website(sender, tenant, **kwargs) -> None:
    """tenant_deleted receiver: the website is gone, and so are its messages' routes (a new one
    with the same schema name never hears of them)."""
    from .models import MessageRoute

    MessageRoute.objects.filter(schema_name=tenant.schema_name).delete()
