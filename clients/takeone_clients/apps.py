from django.apps import AppConfig


class ClientsConfig(AppConfig):
    name = "takeone_clients"
    label = "takeone_clients"
    verbose_name = "Clients"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.capabilities import register
        from takeone_core.contracts.audience import follow_ups_changed, register_book
        from takeone_core.contracts.declaration import declare
        from takeone_core.contracts.happenings import register_happenings
        from takeone_core.contracts.modules import module_switched
        from takeone_core.contracts.notify import register_recipients
        from takeone_core.contracts.visitors import visitors_removed

        from .audience import Book as Audience
        from .capabilities import MANAGE, RULES, VIEW
        from .declaration import CLIENTS, unlink_visitors
        from .happenings import Book
        from .mail_events import Recipients
        from .schedule import module_switched as switched

        register([VIEW], keys="read")
        register([MANAGE], keys="write")
        register([RULES], keys="none")  # the rules send emails: only a person changes them
        declare(CLIENTS)
        register_happenings(Book())  # every module's happenings go into the client book
        register_recipients(Recipients())  # the mail service's bounces and complaints
        register_book(Audience())  # a marketing app keeps in step with the book
        follow_ups_changed.connect(_start_again, dispatch_uid="clients.follow_ups_changed")
        visitors_removed.connect(unlink_visitors, dispatch_uid="clients.unlink_visitors")
        module_switched.connect(switched, dispatch_uid="clients.module_switched")


def _start_again(sender, **kwargs) -> None:
    """contracts.audience.follow_ups_changed: the app that sent the follow-ups went; the rules
    that email start again from now, as when the owner chooses."""
    from .settings_panels import start_again

    start_again()
