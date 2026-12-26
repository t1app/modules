from django.apps import AppConfig
from django.core.checks import register as register_check


class ThemesConfig(AppConfig):
    name = "takeone_core.themes"
    label = "takeone_themes"
    verbose_name = "Site themes"

    def ready(self):
        from takeone_core.contracts.modules import Sweep
        from takeone_core.tenancy.signals import (
            tenant_deleted,
            tenant_deleting,
            tenant_schema_ready,
        )
        from takeone_core.tenancy.sweeps import register

        from . import jobs
        from .checks import repositories_work
        from .models import create_site_theme, delete_repository, note_repository

        tenant_schema_ready.connect(create_site_theme, dispatch_uid="takeone_themes.site_theme")
        tenant_deleting.connect(note_repository, dispatch_uid="takeone_themes.note_repository")
        tenant_deleted.connect(delete_repository, dispatch_uid="takeone_themes.repository")
        register_check(repositories_work)

        def prune_versions() -> None:
            jobs.prune_versions()

        register("themes", Sweep("prune_versions", "daily", prune_versions, suspended=True))
