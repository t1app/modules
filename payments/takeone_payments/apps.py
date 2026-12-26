from django.apps import AppConfig


class PaymentsConfig(AppConfig):
    name = "takeone_payments"
    label = "takeone_payments"
    verbose_name = "Payments"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.capabilities import register
        from takeone_core.contracts.declaration import declare
        from takeone_core.contracts.payments import register_payments

        from .capabilities import MANAGE, VIEW
        from .declaration import PAYMENTS
        from .service import PaymentsService

        register([VIEW], keys="read")
        register([MANAGE], keys="none", owner_only=True)
        declare(PAYMENTS)
        register_payments(PaymentsService())
