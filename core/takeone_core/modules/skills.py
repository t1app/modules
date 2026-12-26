"""The platform's side of modules' skills and helper agents (docs/modules/standard.md §3): a
skill's body for the AI, and what in a declaration breaks the standard. Not part of the
contract: a module declares `Skill`s and `Helper`s (takeone_core.contracts.declaration)
and never calls this."""

from typing import get_args

from takeone_core.contracts.declaration import (
    DESCRIPTION_MAX,
    SKILL_NAME,
    ModuleDeclaration,
    Size,
    Skill,
    frontmatter,
    skill_file,
)
from takeone_core.contracts.tools import FILE_TOOLS

SKILL_MAX_CHARS = 60_000
# The platform's own skills (how a site should look; the files the owner sends), which no
# module's may shadow.
DESIGN_SKILL = "site-design"
FILES_SKILL = "owner-files"
# The skills the platform makes: of `Assistant.guide`, and of the reference of its parts for a
# website, which the kit has.
GUIDE = "guide"
REFERENCE = "reference"


def mounted_name(module: str, skill: str) -> str:
    """The name a module's skill (or helper) is mounted under: `<module>-<skill>`."""
    return f"{module}-{skill}"


def body(skill: Skill) -> str:
    """What the AI reads when it loads the skill: SKILL.md without its frontmatter, then
    every other `*.md` of its folder, in name order, under a `## <file>` heading.
    ValueError over SKILL_MAX_CHARS (sizes are checked before anything is read), or for
    a file that is a link or leads outside the folder."""
    files = [skill_file(skill.folder, skill.folder / "SKILL.md")] + [
        skill_file(skill.folder, path)
        for path in sorted(skill.folder.glob("*.md"))
        if path.name != "SKILL.md"
    ]
    # UTF-8 is at most 4 bytes a character: more bytes than that can't fit.
    if sum(path.stat().st_size for path in files) > 4 * SKILL_MAX_CHARS:
        raise ValueError(f"the skill {skill.name} is over {SKILL_MAX_CHARS} characters")
    parts = [frontmatter(files[0].read_text(encoding="utf-8"))[1].strip()]
    for path in files[1:]:
        parts.append(f"## {path.name}\n\n{path.read_text(encoding='utf-8').strip()}")
    out = "\n\n".join(parts) + "\n"
    if len(out) > SKILL_MAX_CHARS:
        raise ValueError(f"the skill {skill.name} is over {SKILL_MAX_CHARS} characters")
    return out


def problems(decl: ModuleDeclaration) -> list[str]:
    """What in `decl`'s skills and helpers breaks the standard (empty when nothing)."""
    out: list[str] = []
    try:
        skills = decl.assistant.skills() if decl.assistant.skills else []
    except ValueError as exc:  # a bad skill folder (skills_beside)
        return [f"{decl.module}: {exc}"]
    helpers = decl.assistant.helpers() if decl.assistant.helpers else []
    own_tools = {t.name for t in decl.assistant.tools()} if decl.assistant.tools else set()
    prefix = f"{decl.module}_"

    names = [s.name for s in skills]
    for name in sorted({n for n in names if names.count(n) > 1}):
        out.append(f"{decl.module}: the skill {name} is declared twice")
    for name in names:
        mounted = mounted_name(decl.module, name)
        if mounted in (DESIGN_SKILL, FILES_SKILL):
            out.append(f"{decl.module}: the skill {name} would be mounted as {mounted}")
        if name in (GUIDE, REFERENCE):
            out.append(f"{decl.module}: the skill {name} is made by the platform")

    helper_names = [h.name for h in helpers]
    for name in sorted({n for n in helper_names if helper_names.count(n) > 1}):
        out.append(f"{decl.module}: the helper {name} is declared twice")
    for helper in helpers:
        where = f"{decl.module}: the helper {helper.name}"
        if not SKILL_NAME.fullmatch(helper.name):
            out.append(f"{where}: its name must match {SKILL_NAME.pattern}")
        if (
            not helper.description.startswith("Use when")
            or "\n" in helper.description
            or len(helper.description) > DESCRIPTION_MAX
        ):
            out.append(f"{where}: its description isn't one 'Use when…' line")
        if helper.skill not in names:
            out.append(f"{where}: its skill {helper.skill} isn't one of the module's")
        if helper.size not in get_args(Size):
            out.append(f"{where}: unknown size {helper.size}")
        for tool in helper.tools:
            if tool in FILE_TOOLS or (tool.startswith(prefix) and tool in own_tools):
                continue
            out.append(f"{where}: the tool {tool} is neither the module's own nor a file tool")
    return out
