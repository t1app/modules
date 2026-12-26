"""Which of the website's images its pages show, for the image library
(takeone_core.media.library).

**What visitors get** (`shown_live`) is read from the output of the live version: its pages say
what they show, whatever the code that made them. An output never changes, so its pages are read
once and the answer is kept with the version (`SiteVersion.pictures`), under the output's prefix:
a version that is built again has a new one, and what was kept for the old no longer counts.
Keeping it writes the version's row, and whoever locks a version locks the site first
(themes.files.lock_site). So it is kept only by a caller that holds that lock, or outside any
transaction, where the write holds nothing else up.

**What a version's pages name** (`named_by_pages`) is read from its files, since only a deployed
version is built: a page names a picture when its code does, or code it imports, or the texts
that code reads, or when it is the one for a link to the page. It says where to look, and never
alone whether a picture may go (`SiteVersion.named` has them all).
"""

import json
import re

from django.db import connection

from takeone_core.media.images import KEY_IN_TEXT_RE
from takeone_core.media.storage import files_under

from .builds import own_output, read_output
from .content import CONTENT_PATH, page_key
from .models import SiteVersion
from .project import PageSpec, page_words, pages_json, template_file, with_imports

# The kit's address of an image (packages/base/src/image.tsx).
SHOWN_RE = re.compile(r"/_tk/img/(m/[A-Za-z0-9]{16})(?![A-Za-z0-9])")
NOT_FOUND = "the page for a wrong address"
# The keys of content.json that a file may read: whole, or as a prefix.
TEXT_KEY_RE = re.compile(r"""['"`]([a-z0-9-]+(?:\.[a-z0-9-]+)+)['"`]""")


Shown = dict[str, list[str]]  # {media key: the names of the pages that show it}
Read = dict[str, Shown | None]  # by an output's prefix; None: it is gone


def shown_live(version: SiteVersion, read: Read, *, site_locked: bool) -> Shown:
    """What the version's output shows. A parameter page is "every product page". `read`: what
    the caller has read already, by the output's prefix; what is read now is added.
    `site_locked`: whether it holds the site's lock."""
    prefix = version.published_prefix
    kept = version.pictures or {}
    if prefix in kept:
        return kept[prefix]
    if prefix not in read:
        read[prefix] = _read(version, prefix) if own_output(prefix) else None
    found = read[prefix]
    if found is None:
        return {}
    if site_locked or not connection.in_atomic_block:
        version.pictures = {prefix: found}
        SiteVersion.objects.filter(pk=version.pk).update(pictures=version.pictures)
    return found


def _read(version: SiteVersion, prefix: str) -> Shown | None:
    """None when the output is gone, or going: nothing to keep."""
    pages = {name.removeprefix(prefix) for name, _ in files_under(prefix) if name.endswith(".html")}
    if not pages:
        return None
    found: Shown = {}
    for file, name in _with_names(version, pages):
        html = read_output(prefix, file)
        if html is None:
            return None
        for key in dict.fromkeys(SHOWN_RE.findall(html.decode("utf-8", errors="replace"))):
            found.setdefault(key, []).append(name)
    return found


def _named(version: SiteVersion) -> list[tuple[PageSpec, str]]:
    """Its pages, each with its name in the owner's words."""
    try:
        pages, words = pages_json(version.files).pages, page_words(version.files)
    except ValueError:
        return []
    return [(page, name_of(page, words[page.name].title)) for page in pages]


def _with_names(version: SiteVersion, files: set[str]) -> list[tuple[str, str]]:
    """The output's pages with their names, in the site's order; then those it doesn't list."""
    names = {template_file(page.path).lstrip("/"): name for page, name in _named(version)}
    names["404.html"] = NOT_FOUND
    listed = [(file, name) for file, name in names.items() if file in files]
    others = sorted(files - names.keys())
    return listed + [(file, "/" + file.removesuffix("index.html")) for file in others]


def name_of(page: PageSpec, title: str) -> str:
    """The page in the owner's words; a draft says that it is one."""
    name = title
    if page.is_param and page.module:
        name = f"every {page.module.rsplit('.', 1)[-1].replace('_', ' ')} page"
    return f"{name} (draft)" if page.status == "draft" else name


def named_by_pages(version: SiteVersion, *, drafts: bool = True) -> Shown:
    """The pictures that the code of each page names, in the site's order; without `drafts`, of
    the published pages only."""
    files = version.files
    texts = _pictures_in_texts(files)
    found: Shown = {}
    for page, name in _named(version):
        if page.status == "draft" and not drafts:
            continue
        code = "\n".join(files[path] for path in with_imports(files, page.file))
        keys = dict.fromkeys(KEY_IN_TEXT_RE.findall(code))
        keys |= dict.fromkeys(texts.get(page_key(page.name, "image"), []))
        for read in TEXT_KEY_RE.findall(code):
            for entry, pictures in texts.items():
                if entry == read or entry.startswith(f"{read}."):
                    keys |= dict.fromkeys(pictures)
        for key in keys:
            found.setdefault(key, []).append(name)
    return found


def _pictures_in_texts(files: dict[str, str]) -> dict[str, list[str]]:
    """The entries of content.json that hold pictures, with them."""
    try:
        content = json.loads(files.get(CONTENT_PATH, "{}"))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(content, dict):
        return {}
    found = {entry: KEY_IN_TEXT_RE.findall(json.dumps(value)) for entry, value in content.items()}
    return {entry: keys for entry, keys in found.items() if keys}
