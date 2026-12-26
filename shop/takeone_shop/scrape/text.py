"""Text out of another site's HTML, with the standard library's `html.parser` (no
JavaScript, nothing fetched): a product description in the shop's plain format (plan
D13: paragraphs, `- ` list items, `**bold**`, `*italic*`), or a page's visible text.
The result is data: it never carries markup, scripts or styles."""

from __future__ import annotations

import re

from takeone_core.html import BoundedParser

_SKIPPED = frozenset(
    {"script", "style", "noscript", "template", "svg", "iframe", "object", "head", "select"}
)
_PAGE_SKIPPED = _SKIPPED | {"nav", "footer", "form", "button"}
_BLOCKS = frozenset(
    {
        "p", "div", "section", "article", "main", "aside", "header", "footer", "blockquote",
        "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "tr", "dl", "dt", "dd",
        "pre", "figure", "figcaption", "address", "hr", "title", "body", "html",
    }
)  # fmt: skip
_BOLD = frozenset({"strong", "b"})
_ITALIC = frozenset({"em", "i"})
_SPACES = re.compile(r"[ \t\r\f\v ]+")


class _Text(BoundedParser):
    def __init__(self, *, marks: bool, skipped: frozenset[str]):
        super().__init__()
        self.marks = marks
        self.skipped = skipped
        self.depth = 0  # inside skipped elements
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.count(len(attrs))
        if tag in self.skipped:
            self.depth += 1
        elif self.depth:
            return
        elif tag == "li":
            self.parts.append("\n- " if self.marks else "\n")
        elif tag == "br":
            self.parts.append("\n")
        elif tag in _BLOCKS:
            self.parts.append("\n\n")
        elif self.marks and tag in _BOLD:
            self.parts.append("**")
        elif self.marks and tag in _ITALIC:
            self.parts.append("*")

    def handle_startendtag(self, tag, attrs):
        if tag not in self.skipped:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        self.count()
        if tag in self.skipped:
            self.depth = max(0, self.depth - 1)
        elif self.depth:
            return
        elif tag in _BLOCKS:
            self.parts.append("\n\n")
        elif self.marks and tag in _BOLD:
            self.parts.append("**")
        elif self.marks and tag in _ITALIC:
            self.parts.append("*")

    def handle_data(self, data):
        self.count()
        if not self.depth:
            self.parts.append(data)

    def text(self) -> str:
        lines = [_SPACES.sub(" ", line).strip() for line in "".join(self.parts).split("\n")]
        kept: list[str] = []
        for line in lines:
            if self.marks:
                line = line.replace("****", "")  # an empty <strong></strong>
                if line in ("-", "- ", "*", "**"):
                    line = ""
            if line or (kept and kept[-1]):
                kept.append(line)
        return "\n".join(kept).strip()


def _run(html: str, parser: _Text) -> str:
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - whatever the markup, keep what was read
        pass
    return parser.text()


def description_text(html: str) -> str:
    """A description (HTML or plain text) in the shop's plain format."""
    return _run(str(html or ""), _Text(marks=True, skipped=_SKIPPED))


def page_text(html: str) -> str:
    """A page's visible text: no scripts, styles, menus or forms, one block a line."""
    return _run(str(html or ""), _Text(marks=False, skipped=_PAGE_SKIPPED))
