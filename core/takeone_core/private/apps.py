from django.apps import AppConfig


class PrivateConfig(AppConfig):
    name = "takeone_core.private"
    label = "takeone_private"
    verbose_name = "Private files"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.contracts.modules import Sweep
        from takeone_core.tenancy.sweeps import register

        from . import store

        def without_a_row() -> None:
            store.sweep()

        register(
            "private",
            # A suspended website's files expire all the same.
            Sweep("expire", "hourly", store.expire_and_next, suspended=True),
            Sweep("without_a_row", "daily", without_a_row, suspended=True),
        )
