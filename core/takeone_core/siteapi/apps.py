from django.apps import AppConfig


class SiteApiConfig(AppConfig):
    name = "takeone_core.siteapi"
    label = "takeone_siteapi"
    verbose_name = "Site APIs"
    default_auto_field = "django.db.models.BigAutoField"
