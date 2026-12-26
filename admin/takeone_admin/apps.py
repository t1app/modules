from django.apps import AppConfig


class AdminConfig(AppConfig):
    name = "takeone_admin"
    label = "takeone_admin"
    verbose_name = "The admin panel at /admin"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.contracts.modules import Sweep
        from takeone_core.tenancy.sweeps import register

        from . import sessions

        register("admin", Sweep("expired", "daily", sessions.delete_expired, suspended=True))
