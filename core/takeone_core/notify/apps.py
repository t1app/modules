from django.apps import AppConfig


class NotifyConfig(AppConfig):
    name = "takeone_core.notify"
    label = "takeone_notify"
    verbose_name = "Notifications"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.contracts.modules import Sweep
        from takeone_core.tenancy.sweeps import register

        from . import service

        def give_up() -> None:
            service.sweep()

        # On a suspended website too: what waits is personal data.
        register("notify", Sweep("give_up", "hourly", give_up, suspended=True))
