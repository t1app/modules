from django.apps import AppConfig


class FormsConfig(AppConfig):
    name = "takeone_forms"
    label = "takeone_forms"
    verbose_name = "Forms"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.capabilities import register
        from takeone_core.contracts.declaration import declare
        from takeone_core.contracts.files import register_area

        from .capabilities import DELETE, MARK, SETTINGS, VIEW
        from .declaration import FORMS
        from .visitors import AREA

        register([VIEW], keys="read")
        register([MARK, DELETE], keys="write")
        register([SETTINGS], keys="none")
        register_area(AREA)
        declare(FORMS)
