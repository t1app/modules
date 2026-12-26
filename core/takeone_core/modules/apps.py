from django.apps import AppConfig


class ModulesConfig(AppConfig):
    name = "takeone_core.modules"
    label = "takeone_modules"
    verbose_name = "Modules"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.db.models.signals import post_delete, post_save

        from takeone_core.content import once
        from takeone_core.contracts.modules import Sweep
        from takeone_core.private.store import register_area
        from takeone_core.tenancy.sweeps import register

        from . import exports, states
        from .models import ModuleState

        post_save.connect(states.changed, sender=ModuleState)
        post_delete.connect(states.changed, sender=ModuleState)
        register_area(exports.AREA)  # prepared downloads
        register("exports", Sweep("expire", "daily", exports.expire_and_next, suspended=True))
        # The answers kept for a repeated request hold what the items do: a suspended
        # website's go as well.
        register("content", Sweep("answers", "daily", once.purge, suspended=True))
