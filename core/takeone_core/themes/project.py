"""The React project format: what a site version's files may hold, checked before any build.

Project layout (spec "The project"):
    pages.json            which pages there are, in the menu's order: pages: [{name, path,
                          in_nav[, status, module, noindex]}][, structure: "single", all on
                          one page, or "multi", the default] (CMS pages as entries, D17: a
                          page is "draft" or "published", the default; / is published)
    package.json          optional: {"dependencies": {name: version}} only
    bun.lock              written by the install step
    src/pages/<name>.tsx  one default-export component per page; 404.tsx is the not-found page
    src/website.tsx       the frame around every page: its header and its footer
    src/components/...    anything
    src/styles.css        Tailwind v4 entry + the site's tokens
    src/content.json      every visible text, by dotted key (themes/content.py), the pages'
                          titles among them (PageWords)

check_project gives every problem as "<file>: <message>" ("project: ..." for counts and
totals), in a stable order: paths, sizes, pages.json and its page files, styles.css,
content.json and the pages' words in it, package.json. The kit's build checks
(packages/kit/build/checks.ts) run later, inside the build: every text is read, and its key
starts with its page's name.
"""

import bisect
import json
import re
from dataclasses import dataclass
from posixpath import dirname, join, normpath
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from .content import (
    CONTENT_PATH,
    MEDIA_KEY_RE,
    NOT_AN_IMAGE,
    PAGE_WORDS,
    content_errors,
    page_key,
)

MAX_FILES = 300
MAX_FILE_BYTES = 200 * 1024
MAX_TOTAL_BYTES = 3 * 1024 * 1024
MAX_PAGES = 30
MAX_DEPENDENCIES = 40
MAX_PATH_LENGTH = 200
# bun.lock is written by the install step, not the AI; ~40 dependencies can pass 200 KB.
MAX_LOCK_BYTES = 1024 * 1024

# \Z, not $: Python's $ also matches before a final newline.
PATH_RE = re.compile(r"^[a-z0-9][a-z0-9/_.-]*\Z")
TOP_FILES = ("pages.json", "package.json", "bun.lock")
SKELETON_PACKAGES = (
    "react",
    "react-dom",
    "@takeone/base",
    "@takeone/kit",
    "tailwindcss",
    "vite",
)
# The skeleton's devDependencies: the build itself runs on them (sitebuild/runtime/skeleton).
BUILD_PACKAGES = ("@vitejs/plugin-react", "@tailwindcss/vite", "oxc-parser", "magic-string")

PAGE_PATH_RE = re.compile(r"^/(?:[a-z0-9-]{1,40}/){0,3}\Z")
# A parameter page (one page for many addresses, filled at serve time by its module):
# one or two plain segments, then `:slug`, like /products/:slug/.
PARAM = ":slug"
PARAM_PAGE_PATH_RE = re.compile(r"^/(?:[a-z0-9-]{1,40}/){1,2}:slug/\Z")
MAX_PARAM_PAGES = 5
PARAM_TEMPLATE_SEGMENT = "__tk_param__"  # the built template's folder, for :slug
# A module page's filler or role: "<module>" or "<module>.<name>", like shop.product.
PAGE_MODULE_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}(?:\.[a-z][a-z0-9_]{0,39})?\Z")
OWNED_PREFIX = "/{prefix}/ belongs to the {title} module. Choose another address."
MODULE_PAGE_PREFIX = "a {title} page must be under /{prefix}/"
# Where an owner manages their website (takeone_admin): no page can be there.
ADMIN = "admin"
ADMIN_RESERVED = "/admin/ is where you manage your website. Choose another address."
RESERVED_SEGMENTS = ("_tk", "assets", "media", "static", "healthz", "app", ADMIN)
PAGE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}\Z")
# No page's name: src/pages/404.tsx is the not-found page, and the texts of `site.…` are the
# whole website's.
RESERVED_NAMES = ("404", "site")
# The page a preview, a poll or a message names (the app's PAGE_SLUG), e.g. "about".
PAGE_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}\Z")

# npm package names, lower case only, with an optional scope; at most 214 characters.
DEP_NAME_RE = re.compile(r"^(?=.{1,214}\Z)(?:@[a-z0-9-~][a-z0-9-._~]*/)?[a-z0-9-~][a-z0-9-._~]*\Z")
# A registry version: exact, ^ or ~, with an optional pre-release. No URLs, tags or aliases.
DEP_SPEC_RE = re.compile(r"^[~^]?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?\Z", re.ASCII)

PAGES_JSON = "pages.json"
PACKAGE_JSON = "package.json"
STYLES = "src/styles.css"
WEBSITE_FILE = "src/website.tsx"  # the frame around every page

# A file's own imports, and what their names may leave out.
IMPORT_RE = re.compile(r"""\b(?:from|import)\s*\(?\s*['"](\.{1,2}/[^'"]+)['"]""")
ENDINGS = ("", ".tsx", ".ts", ".jsx", ".js", ".json", "/index.tsx", "/index.ts")


class PageSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str  # for good: its file and the keys of its texts have it; its address may change
    path: str
    in_nav: bool
    status: Literal["draft", "published"] = "published"
    # The module whose page this is ("shop.product"): it fills a parameter page at serve
    # time, and its pages live under its address prefixes. None: the owner's own page.
    module: str | None = None
    # Kept out of search engines: out of /sitemap.xml, and marked noindex (a cart or a
    # checkout page, which nobody should land on from a search).
    noindex: bool = False

    @property
    def file(self) -> str:
        return f"src/pages/{self.name}.tsx"

    @property
    def is_param(self) -> bool:
        return self.path.endswith(f"/{PARAM}/")

    @property
    def module_name(self) -> str | None:
        """The module part of `module` ("shop" for "shop.product")."""
        return self.module.split(".", 1)[0] if self.module else None

    @field_validator("path")
    @classmethod
    def _path(cls, path: str) -> str:
        first = path.split("/")[1] if path.count("/") >= 2 else ""
        if first == ADMIN:
            raise ValueError(ADMIN_RESERVED)
        if first in RESERVED_SEGMENTS:
            raise ValueError(f'"{first}" is reserved')
        if PARAM in path:
            if not PARAM_PAGE_PATH_RE.match(path):
                raise ValueError(
                    "a page with a parameter has one or two lower-case words, then :slug, "
                    "like /products/:slug/"
                )
            return path
        if not PAGE_PATH_RE.match(path):
            raise ValueError(
                "a page path is lower-case words between slashes, like / or /about/ "
                "(at most 3 levels)"
            )
        return path

    @field_validator("name")
    @classmethod
    def _name(cls, name: str) -> str:
        if name in RESERVED_NAMES:
            raise ValueError(f"\"{name}\" can't be a page's name")
        if not PAGE_NAME_RE.match(name):
            raise ValueError(
                "a page's name is at most 40 lower-case letters, digits and dashes, like "
                "opening-hours: its file is src/pages/<name>.tsx"
            )
        return name

    @field_validator("module")
    @classmethod
    def _module(cls, module: str | None) -> str | None:
        if module is not None and not PAGE_MODULE_RE.match(module):
            raise ValueError("a page's module is a module name, like shop.product")
        return module

    @model_validator(mode="after")
    def _param_page(self) -> "PageSpec":
        if self.is_param:
            if self.module is None:
                raise ValueError("a page with :slug is a module's page (it needs a module)")
            if self.in_nav:
                raise ValueError("a page with :slug can't be in the menu")
        return self


class PageWords(BaseModel):
    """What a page is called: its words in src/content.json (content.PAGE_WORDS)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=300)
    seo_title: str = Field(default="", max_length=70)  # its whole <title>; "": from its title
    image: str = ""  # for a link to the page (og:image); "": the first photo on it

    @field_validator("image")
    @classmethod
    def _image(cls, image: str) -> str:
        if image and not MEDIA_KEY_RE.match(image):
            raise ValueError(NOT_AN_IMAGE)
        return image


class PagesJson(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # How the website shows the owner's pages in the menu: each at its own address, or all under
    # each other at / (one_page). The kit's <Website> reads it.
    structure: Literal["multi", "single"] = "multi"
    pages: list[PageSpec]

    @field_validator("pages")
    @classmethod
    def _pages(cls, pages: list[PageSpec]) -> list[PageSpec]:
        if len(pages) > MAX_PAGES:
            raise ValueError(f"at most {MAX_PAGES} pages")
        for attr in ("name", "path"):
            seen: set[str] = set()
            for page in pages:
                value = getattr(page, attr)
                if value in seen:
                    raise ValueError(f'the {attr} "{value}" is used twice')
                seen.add(value)
        if sum(page.is_param for page in pages) > MAX_PARAM_PAGES:
            raise ValueError(f"at most {MAX_PARAM_PAGES} pages with :slug")
        if sum(page.path == "/" for page in pages) != 1:
            raise ValueError("exactly one page must have the path /")
        if any(page.path == "/" and page.status != "published" for page in pages):
            raise ValueError("the page / must be published")
        return pages

    @property
    def one_page(self) -> list[PageSpec]:
        """The pages that are a place on `/` in a single-page website, without `/` itself: their
        addresses lead there. The kit's `screensOf` says the same."""
        if self.structure != "single":
            return []
        return [p for p in self.pages if p.module is None and p.in_nav and p.path != "/"]


@dataclass(frozen=True)
class PageInfo:
    slug: str
    title: str
    path: str


SHOWN_CHARS = 60


def _shown(text: str) -> str:
    """Input as an error shows it: control characters and lone surrogates escaped, so an
    error is one line of valid text, and cut after SHOWN_CHARS characters."""
    cut = text[:SHOWN_CHARS]
    shown = "".join(c if c.isprintable() else repr(c)[1:-1] for c in cut)
    return shown + "…" if len(text) > SHOWN_CHARS else shown


def _is_utf8(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def _path_ok(path: str) -> bool:
    if not PATH_RE.match(path) or ".." in path or "//" in path:
        return False
    if path in TOP_FILES:
        return True
    segments = path.split("/")
    # `.git…` (.git, .gitattributes, .gitmodules) means something to Git, which keeps the files.
    plain = all(s not in ("", ".") and not s.startswith(".git") for s in segments)
    return segments[0] == "src" and len(segments) > 1 and plain


def path_allowed(path: str) -> bool:
    """Whether a version may hold a file at `path` (check_project's path rules): at most
    MAX_PATH_LENGTH characters, a top-level file or a plain lower-case path under src/."""
    return len(path) <= MAX_PATH_LENGTH and _path_ok(path)


def _validation_messages(error: ValidationError) -> list[str]:
    messages = []
    for item in error.errors():
        loc = ".".join(_shown(str(part)) for part in item["loc"])
        if item["type"] == "extra_forbidden":
            message = "unknown key"
        else:
            message = item["msg"].removeprefix("Value error, ")
        messages.append(f"{loc}: {message}" if loc else message)
    return messages


def _load_json(file: str, text: str) -> object:
    """The parsed JSON, or ValueError("<file>: not valid JSON (...)"): also for input
    nested too deeply (RecursionError) or with numbers too long to convert."""
    try:
        return json.loads(text)
    except RecursionError as e:
        raise ValueError(f"{file}: not valid JSON (nested too deeply)") from e
    except ValueError as e:  # JSONDecodeError is a ValueError
        raise ValueError(f"{file}: not valid JSON ({e})") from e


def _module_title(module: str) -> str:
    from takeone_core.contracts.declaration import declaration  # the registry reads this module

    try:
        return declaration(module).title
    except KeyError:  # its code is gone
        return module


def prefix_problems(
    pages: list[PageSpec], owned_prefixes: dict[str, tuple[str, str]]
) -> list[tuple[str, str]]:
    """(page path, message) for each page in the wrong place, given the address prefixes
    enabled modules own (`prefixes.owned_prefixes()`: prefix -> (module, setting key)):
    an owner page (no `module`) under an owned prefix, or a module page outside its
    module's prefixes (only checked while the module owns one)."""
    problems = []
    for page in pages:
        first = page.path.split("/")[1]
        owner = owned_prefixes.get(first)
        if page.module is None:
            if owner is not None:
                title = _module_title(owner[0])
                problems.append((page.path, OWNED_PREFIX.format(prefix=first, title=title)))
            continue
        own = sorted(
            prefix
            for prefix, (module, _key) in owned_prefixes.items()
            if module == page.module_name
        )
        if own and first not in own:
            title = _module_title(page.module_name)
            problems.append(
                (page.path, MODULE_PAGE_PREFIX.format(title=title, prefix="/ or /".join(own)))
            )
    return problems


def _pages_errors(
    files: dict[str, str], owned_prefixes: dict[str, tuple[str, str]]
) -> tuple[list[PageSpec], list[str]]:
    """The pages, none when pages.json can't be read, and what is wrong with them."""
    if PAGES_JSON not in files:
        return [], [f"{PAGES_JSON}: missing"]
    try:
        data = _load_json(PAGES_JSON, files[PAGES_JSON])
    except ValueError as e:
        return [], [str(e)]
    try:
        pages = PagesJson.model_validate(data).pages
    except ValidationError as e:
        return [], [f"{PAGES_JSON}: {m}" for m in _validation_messages(e)]
    missing = [page.file for page in pages if page.file not in files]
    return pages, (
        [f"{file}: missing (its page is in {PAGES_JSON})" for file in missing]
        + [f"{path}: {message}" for path, message in _unknown_modules(pages)]
        + [f"{path}: {message}" for path, message in prefix_problems(pages, owned_prefixes)]
    )


UNKNOWN_MODULE = '"{module}" is not a module (only a module\'s own pages name one)'


def _unknown_modules(pages: list[PageSpec]) -> list[tuple[str, str]]:
    """A page naming a module that isn't declared: refused, or any `module` would take a
    page out of the owned-prefix rule."""
    from takeone_core.contracts.declaration import declarations  # the registry reads this module

    declared = {decl.module for decl in declarations()}
    return [
        (page.path, UNKNOWN_MODULE.format(module=page.module))
        for page in pages
        if page.module is not None and page.module_name not in declared
    ]


def _package_errors(text: str) -> list[str]:
    def error(message: str) -> list[str]:
        return [f"{PACKAGE_JSON}: {message}"]

    try:
        data = _load_json(PACKAGE_JSON, text)
    except ValueError as e:
        return [str(e)]
    if not isinstance(data, dict):
        return error('must be an object with only "dependencies"')
    errors = [
        f'{PACKAGE_JSON}: "{_shown(key)}" is not allowed (only "dependencies")'
        for key in data
        if key != "dependencies"
    ]
    deps = data.get("dependencies", {})
    if not isinstance(deps, dict):
        return errors + error('"dependencies" must be an object of names and versions')
    if len(deps) > MAX_DEPENDENCIES:
        errors += error(f"at most {MAX_DEPENDENCIES} dependencies")
    for name, spec in deps.items():
        if not DEP_NAME_RE.match(name):
            errors += error(f'"{_shown(name)}" is not a valid package name')
        elif name in SKELETON_PACKAGES:
            errors += error(f'"{name}" is part of the site skeleton and can\'t be listed')
        elif name in BUILD_PACKAGES:
            errors += error(f'"{name}" is part of the site build and can\'t be listed')
        elif name.startswith("@takeone/"):
            errors += error(f'"{name}": @takeone/ packages come only with the kit')
        elif not isinstance(spec, str):
            errors += error(f'"{name}": the version must be a string like 1.2.3, ^1.2.3 or ~1.2.3')
        elif not DEP_SPEC_RE.match(spec):
            errors += error(
                f'"{name}": "{_shown(spec)}" is not a version '
                "(use one like 1.2.3, ^1.2.3 or ~1.2.3)"
            )
    return errors


def _content_errors(files: dict[str, str]) -> list[str]:
    if CONTENT_PATH not in files:
        return [f"{CONTENT_PATH}: missing"]
    return [f"{CONTENT_PATH}: {m}" for m in content_errors(files[CONTENT_PATH])]


NO_TITLE = "missing (every page has a title, for the menu and the browser's tab)"


def _content_object(files: dict[str, str]) -> dict | None:
    """src/content.json; None when it is missing or isn't an object."""
    try:
        content = json.loads(files.get(CONTENT_PATH, ""))
    except (ValueError, RecursionError):
        return None
    return content if isinstance(content, dict) else None


def _word_problems(field: str, value: object) -> list[str]:
    try:
        PageWords(**{"title": "Title", field: value})
    except ValidationError as e:
        return [item["msg"].removeprefix("Value error, ") for item in e.errors()]
    return []


def _page_words_errors(files: dict[str, str], pages: list[PageSpec]) -> list[str]:
    content = _content_object(files)
    if content is None:
        return []  # _content_errors says so
    errors = []
    for page in pages:
        for field in PAGE_WORDS:
            key = page_key(page.name, field)
            if key in content:
                errors += [f"{key}: {m}" for m in _word_problems(field, content[key])]
            elif field == "title":
                errors.append(f"{key}: {NO_TITLE}")
    return [f"{CONTENT_PATH}: {e}" for e in errors]


def check_project(
    files: dict[str, str], *, owned_prefixes: dict[str, tuple[str, str]] | None = None
) -> list[str]:
    """Every problem with a version's files, or [] when they may be built.
    `owned_prefixes` (`takeone_core.modules.prefixes.owned_prefixes()`): the address
    prefixes enabled modules own, which owner pages may not use (prefix_problems)."""
    errors = []
    allowed = []
    for path in sorted(files):
        if len(path) > MAX_PATH_LENGTH:
            errors.append(f"{_shown(path)}: longer than {MAX_PATH_LENGTH} characters")
        elif not _path_ok(path):
            errors.append(f"{_shown(path)}: path not allowed (use lower-case names under src/)")
        else:
            allowed.append(path)
    # A file "src/a" and a file under "src/a/": the first path after "src/a/" in order.
    for path in allowed:
        i = bisect.bisect_left(allowed, path + "/")
        if i < len(allowed) and allowed[i].startswith(path + "/"):
            errors.append(f"{path}: is both a file and a folder")
    if len(files) > MAX_FILES:
        errors.append(f"project: more than {MAX_FILES} files")
    # surrogatepass: a lone surrogate (possible in tool-call JSON) is counted, then refused.
    sizes = {path: len(text.encode(errors="surrogatepass")) for path, text in files.items()}
    for path in sorted(files):
        cap = MAX_LOCK_BYTES if path == "bun.lock" else MAX_FILE_BYTES
        if sizes[path] > cap:
            errors.append(f"{_shown(path)}: larger than {cap // 1024} KB")
        if not _is_utf8(files[path]):
            errors.append(f"{_shown(path)}: not valid UTF-8 text")
    if sum(sizes.values()) > MAX_TOTAL_BYTES:
        errors.append(f"project: more than {MAX_TOTAL_BYTES // (1024 * 1024)} MB in total")
    pages, pages_errors = _pages_errors(files, owned_prefixes or {})
    errors += pages_errors
    if STYLES not in files:
        errors.append(f"{STYLES}: missing")
    errors += _content_errors(files)
    errors += _page_words_errors(files, pages)
    if PACKAGE_JSON in files:
        errors += _package_errors(files[PACKAGE_JSON])
    return errors


def pages_json(files: dict[str, str]) -> PagesJson:
    """The parsed pages.json. Raises ValueError when it is missing or invalid."""
    if PAGES_JSON not in files:
        raise ValueError(f"{PAGES_JSON}: missing")
    return PagesJson.model_validate(_load_json(PAGES_JSON, files[PAGES_JSON]))


def page_words(files: dict[str, str]) -> dict[str, PageWords]:
    """What each page is called, by the page's name. While the AI is still writing a site, a
    word that is missing or breaks a rule is empty, and a title then the page's name. Raises
    ValueError as pages_json does."""
    content = _content_object(files) or {}
    found = {}
    for page in pages_json(files).pages:
        given = {field: content.get(page_key(page.name, field)) for field in PAGE_WORDS}
        right = {field: value for field, value in given.items() if not _word_problems(field, value)}
        found[page.name] = PageWords(**{"title": page.name, **right})
    return found


def site_name(files: dict[str, str]) -> str:
    """The website's name (`site.name`), or ""."""
    name = (_content_object(files) or {}).get("site.name")
    return name.strip() if isinstance(name, str) else ""


def dependencies(files: dict[str, str]) -> dict[str, str]:
    """The version's own dependencies (without the skeleton's); {} without a package.json.
    Call it on files check_project passed."""
    if PACKAGE_JSON not in files:
        return {}
    return dict(json.loads(files[PACKAGE_JSON]).get("dependencies", {}))


def with_imports(files: dict[str, str], file: str) -> list[str]:
    """`file` and every file of the site that it imports, however far down, without the texts."""
    seen: dict[str, None] = {}
    waiting = [file]
    while waiting:
        path = waiting.pop()
        if path in seen or path not in files or path == CONTENT_PATH:
            continue
        seen[path] = None
        for name in IMPORT_RE.findall(files[path]):
            target = normpath(join(dirname(path), name))
            waiting += [target + ending for ending in ENDINGS if target + ending in files][:1]
    return list(seen)


def param_pages(files: dict[str, str]) -> list[PageSpec]:
    """The parameter pages (/products/:slug/), with their `module`. Call it on checked
    files."""
    return [page for page in pages_json(files).pages if page.is_param]


def template_file(path: str) -> str:
    """The built template of a parameter page: /products/:slug/ ->
    products/__tk_param__/index.html."""
    return path.strip("/").replace(PARAM, PARAM_TEMPLATE_SEGMENT) + "/index.html"


def is_admin(url_path: str) -> bool:
    """Whether an address is /admin or below it."""
    return url_path.split("/")[1:2] == [ADMIN]


def page_infos(files: dict[str, str]) -> list[PageInfo]:
    """The pages, home first, then in pages.json's order. Raises ValueError as pages_json
    does."""
    pages, words = pages_json(files).pages, page_words(files)
    ordered = [p for p in pages if p.path == "/"] + [p for p in pages if p.path != "/"]
    return [PageInfo(slug=p.name, title=words[p.name].title, path=p.path) for p in ordered]
