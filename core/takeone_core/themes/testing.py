"""A minimal valid site for tests in any module: a React project, and a version with its output."""

import json

from .content import PAGE_WORDS, is_page_word, page_key

PLAIN_PAGE = "export default function P() {\n  return <p />\n}\n"

# A minimal valid React project (themes.project): the same files as
# sitebuild/runtime/minimal/, which a test keeps equal.
MINIMAL_PROJECT: dict[str, str] = {
    "pages.json": (
        '{\n  "pages": [\n    { "name": "home", "path": "/", "in_nav": true }\n  ]\n}\n'
    ),
    "src/styles.css": "@theme {\n  --color-primary: #1f2937;\n}\n",
    "src/content.json": (
        '{\n  "site.pages.home.title": "Home",\n  "home.title": "Hello",\n'
        '  "site.skip": "Skip to content",\n  "site.not-found": "Page not found"\n}\n'
    ),
    "src/website.tsx": (
        "import { Website } from '@takeone/kit/websites'\n"
        "\n"
        "export default function WebsiteFrame() {\n"
        "  return <Website />\n"
        "}\n"
    ),
    "src/pages/home.tsx": (
        "import { Text } from '@takeone/base'\n"
        "import { Screen } from '@takeone/kit/websites'\n"
        "\n"
        "export default function Home() {\n"
        "  return (\n"
        '    <Screen className="p-8">\n'
        '      <Text k="home.title" as="h1" className="text-primary" />\n'
        "    </Screen>\n"
        "  )\n"
        "}\n"
    ),
}


def with_pages(files: dict[str, str], pages: list[dict], **site) -> dict[str, str]:
    """`files` with these pages, in this order: each an entry of pages.json with its words
    beside it (`title`, else its name; `description`, `seo_title`, `image`). A page without a file
    gets a plain one. `site`: the rest of pages.json."""
    content = {
        key: text
        for key, text in json.loads(files.get("src/content.json", "{}")).items()
        if not is_page_word(key)
    }
    out, listed = dict(files), []
    for page in pages:
        words = {"title": page.get("title", page["name"])}
        words |= {field: page[field] for field in PAGE_WORDS if field in page}
        content |= {page_key(page["name"], field): text for field, text in words.items()}
        listed.append({key: value for key, value in page.items() if key not in PAGE_WORDS})
        out.setdefault(f"src/pages/{page['name']}.tsx", PLAIN_PAGE)
    out["pages.json"] = json.dumps({**site, "pages": listed}, indent=2) + "\n"
    out["src/content.json"] = json.dumps(content, indent=2) + "\n"
    return out


def with_page(
    files: dict[str, str], name: str, path: str, code: str = PLAIN_PAGE, **more
) -> dict[str, str]:
    """`files` with one page more, the last one; `more`: the rest of it, as in `with_pages`."""
    page = {"name": name, "path": path, "in_nav": True, **more}
    return with_pages({**files, f"src/pages/{name}.tsx": code}, [*listed_pages(files), page])


def with_texts(files: dict[str, str], texts: dict) -> dict[str, str]:
    """`files` with these entries of content.json too; None takes one out."""
    content = json.loads(files["src/content.json"]) | texts
    content = {key: text for key, text in content.items() if text is not None}
    return {**files, "src/content.json": json.dumps(content, indent=2) + "\n"}


def listed_pages(files: dict[str, str]) -> list[dict]:
    """The pages of `files` as `with_pages` takes them: each entry with its words beside it."""
    content = json.loads(files["src/content.json"])
    return [
        page
        | {
            field: content[key]
            for field in PAGE_WORDS
            if (key := page_key(page["name"], field)) in content
        }
        for page in json.loads(files["pages.json"])["pages"]
    ]


def built_version(site, files: dict[str, str] = MINIMAL_PROJECT, **create_kwargs):
    """A version of `files` (by default the minimal project) as a deploy leaves it but for the
    publishing: built through the configured builder (the fake in tests), its output stored,
    inside the site's business. Extra keywords go to SiteVersion.create_next (label and
    created_by_action have defaults)."""
    # Test helper only: building lives in the platform (the sitebuild client).
    from takeone_platform.sites.build import build_files, store

    from .models import SiteVersion

    output = build_files(files)
    create_kwargs.setdefault("label", "Built")
    create_kwargs.setdefault("created_by_action", "test")
    version = SiteVersion.create_next(site, files, **create_kwargs)
    version.take_output(store(output), output.runtime)
    return version
