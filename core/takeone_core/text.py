"""Small rules about text that several doors share: what counts as one line, what a language
tag is, and how a file's size is written for people.

The patterns are for the whole text, in a Pydantic `pattern`. In plain Python ask
`is_one_line`: there a `$` would let a line break at the very end through."""

import re

# One character of one line: no control character (NUL, tabs and line breaks included, the
# C1 ones too) and neither of Unicode's own line breaks. Text that lands on a line of an
# email, a page or a prompt can't start a line of its own with it.
ONE_LINE_CHAR = r"[^\x00-\x1f\x7f-\x9f\u2028\u2029]"
ONE_LINE = rf"^{ONE_LINE_CHAR}*$"
# A longer text: tabs and ordinary line breaks too, nothing else of the kind.
NOTE = r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]*$"

_ONE_LINE = re.compile(ONE_LINE)

LANGUAGE_TAG_MAX = 35  # a language tag longer than any usual one isn't read
_LANGUAGE_TAG = re.compile(r"([A-Za-z]{2,3})(?:[-_][A-Za-z0-9]{1,8})*")


def is_one_line(text: str) -> bool:
    """Whether `text` is one line without control characters (ONE_LINE)."""
    return _ONE_LINE.fullmatch(text) is not None


def language_tag(raw) -> str:
    """The primary language of the language tag `raw`, lower-case ("bg" of "bg-BG"), or ""
    when it isn't one: two or three letters, then any subtags. What a browser sends, so
    anything else is taken as no language (the visitors' sign-up, the shop's checkout)."""
    if not isinstance(raw, str) or len(raw) > LANGUAGE_TAG_MAX:
        return ""
    found = _LANGUAGE_TAG.fullmatch(raw)
    return found[1].lower() if found else ""


def human_size(size: int) -> str:
    """Bytes for people: "62 bytes", "1 KB", "1.5 MB", "5 GB". One decimal, rounded up, so
    that a file just over a limit never reads as the limit itself. The app writes sizes the
    same way (`humanSize` in frontend/src/copy.ts)."""
    if size < 1024:
        return f"{size} bytes"
    unit, name = 1024, "KB"
    for bigger in ("MB", "GB"):
        if _tenths(size, unit) < 10240:  # else it would read as 1024 of this unit
            break
        unit, name = unit * 1024, bigger
    return f"{_tenths(size, unit) / 10:.1f}".removesuffix(".0") + f" {name}"


def _tenths(size: int, unit: int) -> int:
    return -(-size * 10 // unit)
