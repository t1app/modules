from django.apps import AppConfig


class MailConfig(AppConfig):
    name = "takeone_mail"
    label = "takeone_mail"
    verbose_name = "Mail"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.capabilities import register
        from takeone_core.contracts.declaration import declare
        from takeone_core.contracts.notify import register_senders

        from .capabilities import MANAGE, VIEW
        from .declaration import MAIL
        from .senders import WebsiteSenders

        register([VIEW], keys="read")
        # A person's only: the key is never given to or by an API key or the AI.
        register([MANAGE], keys="none", owner_only=True)
        declare(MAIL)
        register_senders(WebsiteSenders())
