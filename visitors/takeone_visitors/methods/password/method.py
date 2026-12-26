from takeone_core.contracts.declaration import Setting

from ...capabilities import MANAGE
from ..base import SignInMethod


class Password(SignInMethod):
    name = "password"
    setting = Setting(
        "password",
        "bool",
        False,
        "Sign in with a password",
        "Visitors choose a password, and confirm their email with a code the first time and when "
        "they forget it. Switched off, the passwords are kept for when it is on again.",
        MANAGE,
    )
    private = {"VisitorPassword": "A secret: a visitor's password as a hash."}
    stays = {"VisitorPassword": "A secret: they choose one anew there, with a code by email."}

    def router(self):
        from .site import router

        return router


METHOD = Password()
