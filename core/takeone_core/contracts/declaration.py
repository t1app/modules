"""What a module declares, once, in its AppConfig.ready (docs/modules/standard.md §3): one
`ModuleDeclaration`. It is all the platform knows of a module: its content is managed, its
doors are mounted, its settings drawn, its pages added and its tools, texts and helpers given to
the AI from here, never by an import of the module.

What every module says of itself is a field of the declaration. The rest is in groups, and a
module fills only the ones it has something for: `Settings`, `Doors`, `Website`, `Data` and
`Assistant`. An empty group reads like one with nothing in it, so a reader never
asks whether it is there. A new feature is a field of the group it belongs to."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Literal

from takeone_core.themes.project import PageSpec

from .content import ContentType
from .exports import Export
from .happenings import Kind
from .modules import Sweep
from .payments import PaymentOutcome
from .screens import Panel


@dataclass(frozen=True)
class Setting:
    """One per-website setting. `prefix` holds one lowercase address segment (D15). `picks` is
    a list to tick: its value is the list of the values ticked (none is fine), out of
    `picks()`, which is read each time the settings are shown or changed."""

    key: str
    kind: Literal["bool", "int", "choice", "text", "prefix", "picks"]
    default: Any
    label: str
    help: str
    capability: str  # needed to change it
    choices: tuple[tuple[str, str], ...] = ()  # (value, label), for `choice`
    min: int | None = None  # for `int`
    max: int | None = None
    max_length: int = 200  # for `text`
    # For `picks`: (value, label, how many), in the order shown (the module sorts them).
    picks: Callable[[], Iterable[tuple[str, str, int]]] | None = None

    def __post_init__(self):
        if self.kind == "picks":
            if not callable(self.picks):
                raise ValueError(f"setting {self.key}: a `picks` setting has its `picks()`")
            if not isinstance(self.default, list):
                raise ValueError(f"setting {self.key}: a `picks` setting's default is a list")


@dataclass(frozen=True)
class Limit:
    """A plan limit shown read-only (plans.limit(tenant, key, default))."""

    key: str
    label: str
    unit: Literal["bytes", "count"]
    default: int


@dataclass(frozen=True)
class PreparedPages:
    """A module's prepared pages (spec 8956e8e), added to the site when it is turned on:
    their pages.json entries (module pages, `module` set), which page of the kit each one is
    made from, by its name (`sources`; their code is the kit's, in
    `src/modules/<module>/pages/`), and their texts: content.json entries under each page's
    `module` value (`shop.index.title` for the page `shop.index`), and its words
    (`site.pages.<name>.title`), added beside the page without replacing a key the site has."""

    sources: dict[str, str]
    pages: list[PageSpec]
    content: dict[str, Any] = field(default_factory=dict)


# A skill's or a helper's name: mounted as `<module>-<name>` (docs/modules/standard.md §3).
SKILL_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
# A kind of happening's key: named `<module>.<key>` (contracts.happenings).
HAPPENING_KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")
DESCRIPTION_MAX = 300
Size = Literal["small", "medium", "large"]


def _check_name_and_description(what: str, name: str, description: str) -> None:
    if not SKILL_NAME.fullmatch(name):
        raise ValueError(f"{what} name must match {SKILL_NAME.pattern}: {name!r}")
    if (
        not description.startswith("Use when")
        or "\n" in description
        or len(description) > DESCRIPTION_MAX
    ):
        raise ValueError(
            f"{what} {name}: the description is one line starting 'Use when', "
            f"at most {DESCRIPTION_MAX} characters"
        )


@dataclass(frozen=True)
class Skill:
    """A skill of the module (docs/modules/standard.md §3): the folder `skills/<name>/` beside
    the module, with `SKILL.md` (frontmatter `name` and `description`, then the body)
    and optional reference files (`*.md`). `description` is its one "Use when…" line,
    which the AI always sees; the body is read only when the AI needs it. Made by
    `skills_beside`."""

    name: str
    description: str
    folder: Path

    def __post_init__(self):
        _check_name_and_description("skill", self.name, self.description)


@dataclass(frozen=True)
class Helper:
    """A helper agent of the module: `skill` (one of the module's) is its prompt, and it
    may use exactly `tools`: the module's own tools and the platform's file tools
    (`contracts.tools.FILE_TOOLS`), by name. `size` names how capable a model it needs;
    the platform picks the model."""

    name: str
    description: str  # "Use when…", one line
    skill: str
    tools: tuple[str, ...]
    size: Size


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What the owner sets for the module on each website."""

    fields: tuple[Setting, ...] = ()
    # (old values, new values) -> a refusal message, or None to accept.
    validate: Callable[[dict, dict], str | None] | None = None
    limits: tuple[Limit, ...] = ()
    view_capability: str = ""  # needed to see them
    # Status cards above them, such as an account at a provider (contracts.screens).
    panels: Callable[[], Iterable[Panel]] | None = None


@dataclass(frozen=True, kw_only=True)
class Doors:
    """Its APIs besides that of its content types, which core builds (docs/modules/standard.md
    §4)."""

    # (prefix, actor_of) -> a fresh Ninja router of the owner's endpoints that aren't content
    # (connecting Stripe), under `prefix` ("/sites/{name}/payments"), each acting as
    # `actor_of(request)`; mounted by the app's API and the key API.
    owner: Callable[[str, Callable], Any] | None = None
    # The public routers, mounted under /_tk/api/ on the site's host.
    site: Callable[[], Iterable[Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class Website:
    """What it puts on the website. Its components are the kit's
    (`@takeone/kit/modules/<module>`)."""

    prepared_pages: Callable[[dict], PreparedPages] | None = None  # settings values -> pages


@dataclass(frozen=True, kw_only=True)
class Data:
    """What it stores: every module with models has all of this."""

    # Its data as tables (contracts.exports), which core delivers as one download, also
    # while the module is off.
    export: Callable[[], Export] | None = None
    # Deletes its data on this website, inside the caller's transaction. `keeps`: the models
    # it leaves rows in, each with why.
    delete: Callable[[], None] | None = None
    keeps: dict[str, str] = field(default_factory=dict)
    # An owner may take the website along to a server of their own (takeone_core.taking). All its
    # models go, but these, each with why: a secret, or what is of use only here.
    stays: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class Assistant:
    """What it gives the AI, also while the module is off (contracts.tools)."""

    # Markdown: what the module does, how its tools are used, what owners ask. The platform
    # mounts it as the skill `<module>-guide`.
    guide: Callable[[], str] | None = None
    tools: Callable[[], list[Any]] | None = None  # in a fixed order
    skills: Callable[[], list[Skill]] | None = None  # `skills_beside(__file__, ...)`
    helpers: Callable[[], list[Helper]] | None = None


@dataclass(frozen=True, kw_only=True)
class ModuleDeclaration:
    module: str
    title: str
    description: str = ""
    adds: tuple[str, ...] = ()
    price: str | None = None
    depends_on: tuple[str, ...] = ()
    always_on: bool = False  # switch locked on (the CMS)
    # Why it can't be switched off now ("Disconnect Mailchimp first."), or None: asked by core
    # inside the switch's transaction, like `depends_on`.
    refuse_off: Callable[[], str | None] | None = None

    # What the owner manages in the panel, and programs through the API (contracts.content).
    content: Callable[[], tuple[ContentType, ...]] | None = None

    settings: Settings = Settings()
    doors: Doors = Doors()
    website: Website = Website()
    data: Data = Data()
    assistant: Assistant = Assistant()

    # Payment outcomes for payments this module asked for (contracts.payments.deliver).
    on_payment: Callable[[PaymentOutcome], None] | None = None
    # Its regular work inside every website (contracts.modules.Sweep), which core schedules.
    sweeps: tuple[Sweep, ...] = ()
    # The kinds of happenings to a client it tells of (contracts.happenings.record).
    happenings: tuple[Kind, ...] = ()

    def __post_init__(self):
        names = [sweep.name for sweep in self.sweeps]
        for name in names:
            if names.count(name) > 1:
                raise ValueError(f"{self.module}: two sweeps are named {name}")
        keys = [kind.key for kind in self.happenings]
        for key in keys:
            if not HAPPENING_KEY.fullmatch(key):
                raise ValueError(
                    f"{self.module}: a happening's key must match {HAPPENING_KEY.pattern}: "
                    f"{key[:40]!r}"
                )
            if keys.count(key) > 1:
                raise ValueError(f"{self.module}: two happenings are named {key}")


_declared: dict[str, ModuleDeclaration] = {}


def declare(decl: ModuleDeclaration) -> None:
    """Add a module to the catalogue; a name already declared is a ValueError."""
    if decl.module in _declared:
        raise ValueError(f"module already declared: {decl.module}")
    _declared[decl.module] = decl


def declaration(module: str) -> ModuleDeclaration:
    """The declaration of `module` (KeyError if none)."""
    return _declared[module]


def declarations() -> list[ModuleDeclaration]:
    """Every declared module, in declaration order."""
    return list(_declared.values())


@cache
def text_beside(module_file: str, name: str) -> str:
    """The text of the file `name` (a relative path) next to `module_file` (a module's
    `__file__`), such as its guide, read once."""
    return (Path(module_file).parent / name).read_text(encoding="utf-8")


def skills_beside(module_file: str, *names: str) -> list[Skill]:
    """The skills `names`, each the folder `skills/<name>/` next to `module_file` (a
    module's `__file__`), its SKILL.md's frontmatter read once. ValueError for a name
    that isn't a skill name (checked before any path is made), a folder or SKILL.md that
    is a link or leads outside `skills/`, a missing SKILL.md, a frontmatter `name` other
    than the folder's, or a bad description."""
    for name in names:
        if not SKILL_NAME.fullmatch(name):
            raise ValueError(f"skill name must match {SKILL_NAME.pattern}: {name[:40]!r}")
    return [_skill(str(Path(module_file).parent / "skills"), name) for name in names]


FRONTMATTER_MAX_BYTES = 4096  # what is read of SKILL.md for its name and description


def skill_file(folder: Path, path: Path) -> Path:
    """`path`, a regular file inside `folder` that is no link and resolves inside it;
    ValueError otherwise (a skill's files are read only from its own folder)."""
    if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
        raise ValueError(f"{path}: a skill's files are its folder's own, never links")
    if not path.is_file():
        raise ValueError(f"{path}: not a file")
    return path


@cache
def _skill(skills: str, name: str) -> Skill:
    root = Path(skills)
    path = root / name
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"{path}: a skill's folder is its module's own, never a link")
    if not (path / "SKILL.md").exists():
        raise ValueError(f"no SKILL.md in {path}")
    with skill_file(path, path / "SKILL.md").open("rb") as f:
        head = f.read(FRONTMATTER_MAX_BYTES).decode("utf-8", errors="replace")
    meta = frontmatter(head)[0]
    if meta.get("name") != name:
        raise ValueError(f"{path / 'SKILL.md'}: its name must be its folder's, {name}")
    return Skill(name, meta.get("description", ""), path)


def frontmatter(text: str) -> tuple[dict[str, str], str]:
    """A markdown file's frontmatter (between `---` lines at the top, `key: value` per
    line) and the text after it. No frontmatter: ({}, the text)."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta: dict[str, str] = {}
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return meta, "".join(lines[i + 1 :])
        key, sep, value = line.partition(":")
        if sep:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            meta[key.strip()] = value
    raise ValueError("the frontmatter has no closing ---")
