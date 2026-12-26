from django.apps import AppConfig


class MarketingConfig(AppConfig):
    name = "takeone_marketing"
    label = "takeone_marketing"
    verbose_name = "Marketing"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.capabilities import register
        from takeone_core.contracts.audience import (
            book_changed,
            people_deleted,
            register_follow_ups,
        )
        from takeone_core.contracts.declaration import declare
        from takeone_core.contracts.happenings import recorded

        from . import service
        from .capabilities import MANAGE, VIEW
        from .declaration import MARKETING

        register([VIEW], keys="read")
        # A person's only: the app's access is never given to or by an API key or the AI.
        register([MANAGE], keys="none", owner_only=True)
        declare(MARKETING)
        register_follow_ups(service.FollowUps())
        recorded.connect(service.happening_recorded, dispatch_uid="marketing.recorded")
        book_changed.connect(service.book_changed, dispatch_uid="marketing.book_changed")
        people_deleted.connect(service.people_deleted, dispatch_uid="marketing.people_deleted")
