"""A module's refusals: a rule said no. Each module subclasses Refused once, so every
door (the dashboard API, the key API, the visitors' API, the assistant's tools) answers any module's
refusal the same way without knowing the module.

- `code` is stable for callers, `message` safe to show to the owner. The visitors' API
  shows a message of its own instead (takeone_core.doors).
- `fields` names the places in what was sent, each with its own message: a field's key, or
  `parts.2.price` (takeone_core.contracts.content). Only the content API's callers see it, so
  `message` must make sense without it: the assistant gets nothing else.
- The HTTP status is STATUS's for the code, else 400. A subclass gives only its own codes: those
  of the classes above it still hold.
- The answer's error code is the module's own for "not_found" and "too_large", else
  "refused" (takeone_core.doors).
"""

from collections.abc import Mapping

ANSWER_CODES = frozenset({"not_found", "too_large"})


class Refused(Exception):
    STATUS: dict[str, int] = {"not_found": 404, "too_large": 413}

    def __init_subclass__(cls, **kwargs):  # no module can lose a code by naming its own
        super().__init_subclass__(**kwargs)
        cls.STATUS = {**super(cls, cls).STATUS, **cls.__dict__.get("STATUS", {})}

    def __init__(self, code: str, message: str, fields: Mapping[str, str] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = dict(fields or {})

    @property
    def status(self) -> int:
        return self.STATUS.get(self.code, 400)

    @property
    def answer_code(self) -> str:
        return self.code if self.code in ANSWER_CODES else "refused"
