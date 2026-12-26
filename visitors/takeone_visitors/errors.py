"""The visitors module's refusals (takeone_core.refusals): every door answers them the
same way. Messages never echo input. A sign-in method's own are in its folder."""

from takeone_core.refusals import Refused as CoreRefused

SIGNED_OUT = "You're not signed in."
VISITOR_MISSING = "There's no such visitor."
NAME_TOO_LONG = "A name can be at most 100 characters."
LANGUAGE_WRONG = "That isn't a language."


class Refused(CoreRefused):
    STATUS = {"signed_out": 401}


class SignedOut(Refused):
    def __init__(self):
        super().__init__("signed_out", SIGNED_OUT)


class VisitorMissing(Refused):
    def __init__(self):
        super().__init__("not_found", VISITOR_MISSING)
