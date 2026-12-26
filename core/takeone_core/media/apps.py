from django.apps import AppConfig


class MediaConfig(AppConfig):
    name = "takeone_core.media"
    label = "takeone_media"
    verbose_name = "Media"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.conf import settings
        from django.db.models.signals import post_delete

        from takeone_core.contracts.modules import Sweep
        from takeone_core.tenancy.signals import tenant_deleted
        from takeone_core.tenancy.sweeps import register

        from . import library, limits, staging, unrecorded
        from .models import Media, MediaRendition
        from .signals import delete_file
        from .storage import delete_tenant_files

        tenant_deleted.connect(delete_tenant_files, dispatch_uid="takeone_media.delete_prefix")
        post_delete.connect(delete_file, sender=Media, dispatch_uid="takeone_media.delete_file")
        post_delete.connect(
            delete_file, sender=MediaRendition, dispatch_uid="takeone_media.delete_rendition_file"
        )
        # Images on their way to a module (media.staging): no window, an allowance of their own.
        # A suspended website's leftovers go as well.
        # So do the pictures no version uses; and files that nobody recorded are looked for.
        register(
            "media",
            Sweep("staged", "hourly", staging.purge, suspended=True),
            Sweep("unused", "daily", library.clean_up, suspended=True),
            Sweep("unrecorded", "daily", unrecorded.check, suspended=True),
        )
        limits.register_pool(
            limits.STAGING,
            limits.PoolRule(
                allowance=lambda: settings.TAKEONE_MEDIA_STAGING_BYTES,
                window=False,
                full_message=limits.STAGING_FULL,
                in_code_message=limits.STAGING_IN_CODE,
            ),
        )
        limits.register_pool(
            limits.FORMS,
            limits.PoolRule(
                allowance=lambda: settings.TAKEONE_MEDIA_FORMS_BYTES,
                window=False,
                full_message=limits.FORMS_FULL,
                in_code_message=limits.FORMS_IN_CODE,
                max_pixels=limits.FORMS_MAX_PIXELS,
            ),
        )
