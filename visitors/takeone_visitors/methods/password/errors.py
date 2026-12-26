from ...errors import Refused

PASSWORD_WRONG = "That email and password don't go together."
PASSWORD_WEAK = (
    "A password needs at least 8 characters, not only numbers, and none that many people use."
)


class PasswordWrong(Refused):
    """No visitor, none with a password, or another one: one identical answer for each."""

    def __init__(self):
        super().__init__("password_wrong", PASSWORD_WRONG)


class PasswordWeak(Refused):
    def __init__(self):
        super().__init__("password_weak", PASSWORD_WEAK)
