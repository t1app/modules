"""A site's texts: src/content.json, its keys, and the markup its texts may hold.

content.json is one flat object. Each key is a dotted name (`home.hero.title`); each value
is a text (a string, with the small markup below), an image (a media key, `m/` plus 16
letters or digits, or a stock photo's, `s/` plus its number), or a list of items. An item is
an object whose fields (named like a key's segment: lower-case letters, digits and dashes)
are strings or lists of strings; nothing is nested deeper. A path into a list item adds
numeric segments:
`home.features.items.0.title`.

The website's details (DETAIL_KEYS: its name, contacts, hours and social links) and the words
of each page (PAGE_WORDS: its title, its description, its search title, the picture for a link
to it) are plain values, shown as written and never read as markup, so the markup rules below
aren't for them. Their own rules: the platform's sites.details, and PageWords in themes.project.

Markup: `b strong i em u s small mark br` (no attributes); `a` with only an `href` that is a
site path, a #fragment, https://, mailto: or tel:; `span` with only a `class` of exactly one
of SPAN_CLASSES. Tags are written as the kit's renderer reads them: lower case, each
attribute value in quotes, and only `br` closed with `/>`. The entities `&lt; &gt; &amp;
&quot; &#39;` and numeric ones (of a character) are allowed, each ending with `;`; a bare `<`
is an error. The kit's renderer reads the same cases (packages/base/src/content/markup-cases.json),
and its "render" list is what each valid case shows, asserted on both sides.
"""

import copy
import json
import re
from html.parser import HTMLParser

CONTENT_PATH = "src/content.json"
KEY_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+\Z")
# A stock photo's number, as every door takes it: digits only, and few enough for a bigint.
STOCK_ID = r"[1-9][0-9]{0,11}"
STOCK_KEY_RE = re.compile(rf"^s/{STOCK_ID}\Z")
MEDIA_KEY_RE = re.compile(rf"^(?:m/[A-Za-z0-9]{{16}}|s/{STOCK_ID})\Z")
# Meant as a stock photo's key: one word that starts with s/.
_LIKE_STOCK_RE = re.compile(r"^s/\S*\Z")
# The slots and item fields that hold an image, and what is meant as one there: one word with a
# `:` or a `/`, as an address or a key has. Any other text may be a text of that name.
IMAGE_SLOTS = frozenset({"image", "logo"})
_LIKE_IMAGE_RE = re.compile(r"^\S*[:/]\S*\Z")
NOT_AN_IMAGE = "not an image (m/ and 16 letters or digits, or s/ and a stock photo's number)"
# A list item's field: one key segment, so every text is a key the T tool can edit.
FIELD_RE = re.compile(r"^[a-z0-9-]+\Z")
# The website's details: plain values, not markup.
DETAIL_KEYS = frozenset(
    f"site.{name}"
    for name in (
        *("name", "tagline", "phone", "email", "address"),
        *("time-zone", "hours", "special-hours", "social"),
    )
)

# What a page is called, and what search engines and a link to it show, by the field of
# project.PageWords:
# `site.pages.<the page's name>.<word>`, plain values too.
PAGE_WORDS = {
    "title": "title",
    "description": "description",
    "seo_title": "search-title",
    "image": "image",
}
PAGE_WORD_RE = re.compile(rf"^site\.pages\.[a-z0-9-]+\.(?:{'|'.join(PAGE_WORDS.values())})\Z")

PLAIN_TAGS = frozenset({"b", "strong", "i", "em", "u", "s", "small", "mark"})
SPAN_CLASSES = ("primary", "secondary", "accent", "muted")
HREF_RE = re.compile(r"^(?:/(?![/\\])|#|https://|mailto:|tel:)[^\s\x00-\x1f\x7f]*\Z")
ENTITIES = frozenset({"lt", "gt", "amp", "quot"})
# Tags with no end tag, which the cleaner must not wait to see closed.
VOID_TAGS = frozenset(
    {"br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "wbr"}
)
DROPPED_CONTENT_TAGS = frozenset({"script", "style"})
# A tag as <Text> reads it (packages/base/src/content.tsx OPEN_TAG, CLOSE_TAG); written any
# other way (<B>, class=accent) the kit shows it as text, though HTML would read it as a tag.
WRITTEN_START_RE = re.compile(r"""<[a-z]+(?:\s+[a-z]+(?:\s*=\s*(?:"[^"]*"|'[^']*'))?)*\s*/?>\Z""")
WRITTEN_END_RE = re.compile(r"</[a-z]+\s*>\Z")


def page_key(page: str, field: str) -> str:
    """The key of a word (a field of PAGE_WORDS) of the page named `page`."""
    return f"site.pages.{page}.{PAGE_WORDS[field]}"


def is_page_word(key: str) -> bool:
    return PAGE_WORD_RE.match(key) is not None


def _escape_attr(value: str) -> str:
    return value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


class _Markup(HTMLParser):
    """Walks a text. `problems` collects messages; `out` is the cleaned text."""

    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=False)
        self._text = text
        self._lines = [0, *(m.end() for m in re.finditer("\n", text))]
        self.problems: list[str] = []
        self.out: list[str] = []
        self._open: list[tuple[str, bool]] = []  # (tag, written to out)
        self._skipping: str | None = None  # inside <script> or <style>
        self._closing = False
        self._closed_data: list[str] = []  # what handle_data got during close()

    # What a start tag may be, as (clean attributes, problems); None attributes: drop the tag.
    def _check_tag(self, tag: str, attrs: list[tuple[str, str | None]]):
        names = [name for name, _ in attrs]
        problems = []
        if len(set(names)) != len(names):
            problems.append(f"<{tag}> has an attribute twice")
        if tag in PLAIN_TAGS or tag == "br":
            problems += [f'"{n}" attribute is not allowed on <{tag}>' for n in names]
            return ("", problems)
        if tag == "a":
            problems += [
                f'"{n}" attribute is not allowed on <a> (only href)' for n in names if n != "href"
            ]
            href = dict(attrs).get("href")
            if "href" in names and (href is None or not HREF_RE.match(href)):
                problems.append(
                    f'href "{href}" is not a site path, #fragment, https://, mailto: or tel: link'
                )
                return (None, problems)
            ok = f' href="{_escape_attr(href)}"' if href is not None else ""
            return (ok, problems)
        if tag == "span":
            problems += [
                f'"{n}" attribute is not allowed on <span> (only class)'
                for n in names
                if n != "class"
            ]
            cls = dict(attrs).get("class")
            if cls not in SPAN_CLASSES:
                problems.append(
                    f'class "{cls}" is not allowed on <span> (use one of {", ".join(SPAN_CLASSES)})'
                )
                return (None, problems)
            return (f' class="{cls}"', problems)
        return (None, [f"<{tag}> is not allowed"])

    def _here(self) -> int:
        """Where the token being handled starts in the text."""
        line, column = self.getpos()
        return self._lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if self._skipping:
            return
        if tag in DROPPED_CONTENT_TAGS:
            self.problems.append(f"<{tag}> is not allowed")
            self._skipping = tag
            return
        shown, problems = self._check_tag(tag, attrs)
        self.problems += problems
        written = self.get_starttag_text() or ""
        if shown is not None and not WRITTEN_START_RE.match(written):
            self.problems.append(
                f"{written} must be written in lower case, with each attribute value in quotes"
            )
        elif shown is not None and _kit_attrs(written) != [(n, v or "") for n, v in attrs]:
            self.problems.append(f"{written}: write each & in an attribute as &amp;")
        if tag in VOID_TAGS:
            if tag == "br" and shown is not None:
                self.out.append("<br>")
            return
        self._open.append((tag, shown is not None))
        if shown is not None:
            self.out.append(f"<{tag}{shown}>")

    def handle_startendtag(self, tag, attrs):
        if tag in VOID_TAGS:
            self.handle_starttag(tag, attrs)
            return
        # The kit (as HTML) reads <b/> as an open <b>, not an empty one.
        if not self._skipping and (tag in PLAIN_TAGS or tag in ("a", "span")):
            self.problems.append(f"<{tag}/> is not allowed (write <{tag}></{tag}>)")
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag, as_written=f"</{tag}>")

    def handle_endtag(self, tag, as_written=None):
        if self._skipping:
            if tag == self._skipping:
                self._skipping = None
            return
        if tag in VOID_TAGS:
            self.problems.append(f"</{tag}> has no start")
            return
        tags = [t for t, _ in self._open]
        if tag not in tags:
            self.problems.append(f"</{tag}> has no start")
            return
        if as_written is None:
            end = re.match(r"</[^>]*>?", self._text[self._here() :])
            as_written = end.group() if end else f"</{tag}>"
        if dict(self._open)[tag] and not WRITTEN_END_RE.match(as_written):
            self.problems.append(f"{as_written} must be written in lower case")
        while True:
            open_tag, written = self._open.pop()
            if written:
                self.out.append(f"</{open_tag}>")
            if open_tag == tag:
                return
            self.problems.append(f"<{open_tag}> is not closed before </{tag}>")

    def handle_data(self, data):
        if self._closing:
            self._closed_data.append(data)
        if self._skipping:
            return
        if "<" in data:
            self.problems.append('a "<" in a text must be written &lt;')
        self.out.append(data.replace("<", "&lt;"))

    def _ends_with_semicolon(self, name: str, start: str) -> bool:
        after = self._here() + len(start) + len(name)
        return self._text[after : after + 1] == ";"

    def handle_entityref(self, name):
        if self._skipping:
            return
        if not self._ends_with_semicolon(name, "&"):
            self.problems.append(f"&{name} must end with ; (&{name};)")
            self.out.append(f"&amp;{name}")
        elif name in ENTITIES:
            self.out.append(f"&{name};")
        else:
            self.problems.append(f"&{name}; is not allowed (use &lt; &gt; &amp; &quot; or &#39;)")
            self.out.append(f"&amp;{name};")

    def handle_charref(self, name):
        if self._skipping:
            return
        if not self._ends_with_semicolon(name, "&#"):
            self.problems.append(f"&#{name} must end with ; (&#{name};)")
            self.out.append(f"&amp;#{name}")
        elif not re.fullmatch(r"\d{1,7}|[xX][0-9a-fA-F]{1,6}", name):
            self.problems.append(f"&#{name}; is not a number entity")
            self.out.append(f"&amp;#{name};")
        elif not _character(int(name[1:], 16) if name[0] in "xX" else int(name)):
            self.problems.append(f"&#{name}; is not a character")
            self.out.append(f"&amp;#{name};")
        else:
            self.out.append(f"&#{name};")

    def handle_comment(self, data):
        if not self._skipping:
            self.problems.append("a comment is not allowed")

    def handle_decl(self, decl):
        if not self._skipping:
            self.problems.append("<!…> is not allowed")

    def handle_pi(self, data):
        if not self._skipping:
            self.problems.append("<?…> is not allowed")

    def unknown_decl(self, data):
        self.handle_decl(data)

    def finish(self) -> None:
        # feed() holds back a "<" that might open a tag but never ends; close() would drop
        # it with the rest of the text, so it is read first and handled as plain text.
        leftover = self.rawdata if self.rawdata.startswith("<") and not self._skipping else ""
        # Some Python versions flush part of it in close() (a lone "<"): only what close()
        # didn't hand to handle_data is added.
        self._closing = True
        self.close()
        self._closing = False
        if leftover:
            seen = "".join(self._closed_data)
            self._closed_data = []
            if leftover.startswith(seen):
                self.handle_data(leftover[len(seen) :])
        for tag, written in reversed(self._open):
            self.problems.append(f"<{tag}> is not closed")
            if written:
                self.out.append(f"</{tag}>")
        self._open = []


def _character(code: int) -> bool:
    """Whether a number entity names a character that HTML and the kit both read as that
    character: not a control (but tab and line breaks), a surrogate or a noncharacter,
    which HTML reads as another character or none and the kit as itself or as text."""
    return (
        (code in (9, 10, 13) or 0x20 <= code < 0x7F or 0xA0 <= code <= 0x10FFFF)
        and not 0xD800 <= code <= 0xDFFF
        and not 0xFDD0 <= code <= 0xFDEF
        and code & 0xFFFE != 0xFFFE
    )


_KIT_ATTR_RE = re.compile(r"""([a-z]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?""")
_KIT_ENTITY_RE = re.compile(r"&(?:(lt|gt|amp|quot)|#(\d{1,7}|[xX][0-9a-fA-F]{1,6}));")
_NAMED = {"lt": "<", "gt": ">", "amp": "&", "quot": '"'}


def _kit_decode(text: str) -> str:
    """Entities decoded as the kit's renderer decodes them (content.tsx decode): the four
    named ones and number ones ending with `;`; anything else stays as it is."""

    def one(m: re.Match) -> str:
        if m[1]:
            return _NAMED[m[1]]
        code = int(m[2][1:], 16) if m[2][0] in "xX" else int(m[2])
        ok = 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF
        return chr(code) if ok else m[0]

    return _KIT_ENTITY_RE.sub(one, text)


def _kit_attrs(written: str) -> list[tuple[str, str]]:
    """A start tag's attributes as the kit's renderer reads them (content.tsx ATTR)."""
    rest = written[1:].lstrip("abcdefghijklmnopqrstuvwxyz")
    return [(m[1], _kit_decode(m[2] or m[3] or "")) for m in _KIT_ATTR_RE.finditer(rest)]


def _walk(value: str) -> _Markup:
    parser = _Markup(value)
    parser.feed(value)
    parser.finish()
    return parser


def markup_errors(value: str) -> list[str]:
    """What is wrong with the markup of one text; [] when it only uses the allowlist."""
    return _walk(value).problems


def clean_markup(html: str) -> str:
    """The text with the allowlist applied: a tag that isn't allowed is dropped and its text
    kept, a disallowed attribute is dropped, `script` and `style` go with their content.
    The result passes markup_errors."""
    return "".join(_walk(html).out)


def _text_errors(path: str, value: object, plain: bool) -> list[str]:
    """`plain`: one of the website's details or of a page's words, which isn't markup."""
    if not isinstance(value, str):
        return [f"{path}: must be a text"]
    if plain:
        return []
    in_slot = path.rpartition(".")[2] in IMAGE_SLOTS and _LIKE_IMAGE_RE.match(value)
    if (in_slot or _LIKE_STOCK_RE.match(value)) and not MEDIA_KEY_RE.match(value):
        return [f"{path}: {NOT_AN_IMAGE}"]
    return [f"{path}: {m}" for m in markup_errors(value)]


def _item_errors(path: str, item: object, plain: bool) -> list[str]:
    if not isinstance(item, dict):
        return [f"{path}: an item must be an object"]
    errors = []
    for name, value in item.items():
        here = f"{path}.{name}"
        if not FIELD_RE.match(name):
            errors.append(f"{here}: not a field name (lower-case words, like title)")
        elif isinstance(value, list):
            for i, entry in enumerate(value):
                errors += _text_errors(f"{here}.{i}", entry, plain)
        elif isinstance(value, str):
            errors += _text_errors(here, value, plain)
        else:
            errors.append(f"{here}: must be a text or a list of texts")
    return errors


def content_errors(text: str) -> list[str]:
    """Every problem with the text of src/content.json, each prefixed with its key
    ("home.hero.title: …"); one message for invalid JSON or a top level that isn't an object."""
    try:
        data = json.loads(text)
    except RecursionError:
        return ["not valid JSON (nested too deeply)"]
    except ValueError as e:
        return [f"not valid JSON ({e})"]
    if not isinstance(data, dict):
        return ["must be an object of texts, with a dotted key for each"]
    errors = []
    for key, value in data.items():
        if not KEY_RE.match(key):
            errors.append(
                f"{key}: not a key (lower-case words joined by dots, like home.hero.title)"
            )
            continue
        plain, before = key in DETAIL_KEYS or is_page_word(key), len(errors)
        if isinstance(value, str):
            if not MEDIA_KEY_RE.match(value):
                errors += _text_errors(key, value, plain)
        elif isinstance(value, list):
            for i, item in enumerate(value):
                errors += _item_errors(f"{key}.{i}", item, plain)
        else:
            errors.append(f"{key}: must be a text or a list of items")
        if len(errors) == before and not _storable(value):
            errors.append(f"{key}: holds a broken character (half of a \\u escape pair)")
    return errors


def _storable(value: object) -> bool:
    """Whether every text in `value` can be written as UTF-8: JSON lets "\\ud800" through."""
    try:
        json.dumps(value, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        return False
    return True


def _split(content: dict, path: str) -> tuple[str, list[str]]:
    """The key (the longest dotted prefix of `path` that is a top-level key) and the rest."""
    parts = path.split(".")
    for n in range(len(parts), 0, -1):
        key = ".".join(parts[:n])
        if key in content:
            return key, parts[n:]
    raise KeyError(path)


def _step(node: object, part: str, path: str):
    """The container slot for `part` in `node` (a list index or an item field)."""
    if isinstance(node, list):
        if part.isascii() and part.isdecimal() and int(part) < len(node):
            return int(part)
    elif isinstance(node, dict) and part in node:
        return part
    raise KeyError(path)


def get_path(content: dict, path: str) -> object:
    """The value at `path`: a key, or a key and numeric / field segments into its items.
    KeyError when there is none."""
    key, rest = _split(content, path)
    node = content[key]
    for part in rest:
        node = node[_step(node, part, path)]
    return node


def is_detail(content: dict, path: str) -> bool:
    """Whether the value at `path` is one of the website's details, or inside one.
    KeyError when there is none."""
    return _split(content, path)[0] in DETAIL_KEYS


def set_path(content: dict, path: str, value: str) -> dict:
    """A copy of `content` with the text at `path` replaced. KeyError when the path
    doesn't exist; ValueError when it holds a list or an item rather than a text."""
    key, rest = _split(content, path)
    result = copy.deepcopy(content)
    if not rest:
        if not isinstance(result[key], str):
            raise ValueError(f"{path} is not a text")
        result[key] = value
        return result
    node = result[key]
    for part in rest[:-1]:
        node = node[_step(node, part, path)]
    last = _step(node, rest[-1], path)
    if not isinstance(node[last], str):
        raise ValueError(f"{path} is not a text")
    node[last] = value
    return result
