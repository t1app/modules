from importlib import import_module

from django.apps import AppConfig


class VisitorsConfig(AppConfig):
    name = "takeone_visitors"
    label = "takeone_visitors"
    verbose_name = "Visitor sign-in"
    default_auto_field = "django.db.models.BigAutoField"

    def import_models(self):
        """The module's tables, and those of each way to sign in, from its own folder."""
        super().import_models()
        from .methods import INSTALLED

        for folder in INSTALLED:
            import_module(f"{self.name}.methods.{folder}.models")

    def ready(self):
        from takeone_core.capabilities import register
        from takeone_core.contracts.declaration import declare
        from takeone_core.contracts.visitors import register_visitors

        from .capabilities import MANAGE, VIEW
        from .declaration import VISITORS
        from .profile import SignedIn

        register([VIEW], keys="read")
        register([MANAGE], keys="none")  # only a person removes a visitor
        declare(VISITORS)
        register_visitors(SignedIn())
