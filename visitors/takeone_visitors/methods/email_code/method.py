from django.db.models import Q
from django.utils import timezone
from takeone_core.contracts.declaration import Setting

from ...capabilities import MANAGE
from ..base import SignInMethod
from .models import SignInCode


class EmailCode(SignInMethod):
    name = "email-code"
    setting = Setting(
        "email_code",
        "bool",
        True,
        "Sign in with a code by email",
        "Visitors get a 6-digit code by email each time they sign in. There is no password to "
        "forget. It stays on while no other way is.",
        MANAGE,
    )
    private = {"SignInCode": "A secret, gone within minutes: a sign-in code's hash."}
    stays = {"SignInCode": "A secret, gone within minutes."}

    def router(self):
        from .site import router

        return router

    def delete_expired(self) -> None:
        SignInCode.objects.filter(Q(expires__lte=timezone.now()) | Q(used=True)).delete()

    def delete_all(self) -> None:
        SignInCode.objects.all().delete()


METHOD = EmailCode()
