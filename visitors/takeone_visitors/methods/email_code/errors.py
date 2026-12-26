from ...errors import Refused

CODE_INVALID = "That code is wrong or has expired. Ask for a new one."


class CodeInvalid(Refused):
    """A wrong, expired, used or over-tried code: one identical answer for each."""

    def __init__(self):
        super().__init__("code_invalid", CODE_INVALID)
