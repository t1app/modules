"""The clients module's entry in the module catalogue (docs/specs/2026-12-26-clients-and-follow-
ups-design.md). Off by default. Its settings: whether the emails are written in the clients'
languages, and which (a list to tick, the most spoken first). Its content types (content.py)
are the client book and what was sent; its status panels (settings_panels.py) the rules, with
Pause and Resume, and the languages they aren't written in yet; its happenings (happenings.py)
a visit and a client added. Its sweep sends what the rules say (sending.py), and its public
door is the link that stops them (api/site.py). Its tools for the chat's AI are assistant.py,
with its guide (guide.md), its skills (skills/follow-ups/, skills/import/) and the helper that
imports a list by the second (`client-importer`). Its download is export.py; deleting its data
removes every client, happening, rule and what was sent, but keeps a digest of each address
that stopped the emails."""

from __future__ import annotations

from takeone_core.contracts.declaration import (
    Assistant,
    Data,
    Doors,
    Helper,
    ModuleDeclaration,
    Setting,
    Settings,
    skills_beside,
    text_beside,
)
from takeone_core.contracts.modules import Sweep

from .capabilities import RULES, VIEW
from .happenings import KINDS
from .languages import clients_languages
from .models import Client, ConsentChange, Due, FieldDef, Footer, Happening, Rule, Sent

# Kept when the data is deleted: the least that honours an objection (suppression.py).
KEPT = {
    "Suppression": "Digests of the addresses that stopped the emails, so they stay stopped if "
    "they are added again.",
    "SuppressionSecret": "The key of those digests.",
    "Erased": "Digests of the addresses whose clients were deleted, so a marketing app doesn't "
    "bring them back.",
    "Switched": "When the module was last switched off: nothing that fell due then is sent.",
}


def _content():
    from .content import content_types

    return content_types()


def _panels():
    from .settings_panels import panels

    return panels()


def _owner_router(prefix, actor_of):
    from .settings_panels import build_router

    return build_router(prefix, actor_of=actor_of)


def _site_routers():
    from .api.site import router

    return [router]


def _send():
    from .sending import run_sweep

    return run_sweep()


def _tools():
    from .assistant import tools

    return tools()


def _skills():
    return skills_beside(__file__, "follow-ups", "import")


def _helpers() -> list[Helper]:
    """The client importer: the import skill as its prompt, on a small model (a list's columns
    mapped to clients by the skill's rules, applied in code by table_apply), with only the file
    tools that read the owner's sheets, the module's overview, the one that only adds an
    owner's field a sheet fills (it never changes one), and the save. Its "use when" line is
    the skill's."""
    importer = next(skill for skill in _skills() if skill.name == "import")
    return [
        Helper(
            "client-importer",
            importer.description,
            skill="import",
            tools=(
                "files_list",
                "read_table",
                "table_apply",
                "clients_kinds",
                "clients_field_add",
                "clients_save",
            ),
            size="small",
        )
    ]


def _export():
    from .export import tables

    return tables()


def delete_all() -> None:
    """Delete every row of the module, inside the caller's transaction, but what KEPT names. The
    stopped clients' addresses are remembered first (suppression.py)."""
    from .suppression import erase, remember

    for email in Client.objects.filter(emails="stopped").values_list("email", flat=True):
        remember(email)
    erase(list(Client.objects.values_list("email", flat=True)))
    for model in (Sent, Due, Happening, ConsentChange, Client, Rule, FieldDef, Footer):
        model.objects.all().delete()


def unlink_visitors(sender, visitor_ids: tuple[int, ...], **kwargs) -> None:
    """`visitors_removed`: the client stays, without the account."""
    Client.objects.filter(visitor_id__in=visitor_ids).update(visitor_id=None)


CLIENTS = ModuleDeclaration(
    module="clients",
    title="Clients",
    description="A book of your clients, and emails that follow up by themselves",
    adds=(
        "A book of your clients: when they last came, notes, tags",
        "Emails that follow up by themselves, in your clients' languages",
    ),
    settings=Settings(
        view_capability=VIEW,
        fields=(
            Setting(
                "translate",
                "bool",
                False,
                "Write each email in my clients' languages",
                "The AI writes each email in the languages ticked below too, when it writes "
                "the rule. Each client gets their own; without one, the website's language.",
                RULES,
            ),
            Setting(
                "languages",
                "picks",
                [],
                "Languages",
                "Your clients' languages, with how many speak each. The website's own is "
                "always written.",
                RULES,
                picks=clients_languages,
            ),
        ),
        panels=_panels,
    ),
    doors=Doors(site=_site_routers, owner=_owner_router),
    content=_content,
    happenings=KINDS,
    data=Data(export=_export, delete=delete_all, keeps=KEPT),
    assistant=Assistant(
        tools=_tools,
        guide=lambda: text_beside(__file__, "guide.md"),
        skills=_skills,
        helpers=_helpers,
    ),
    # Only where the module is on: off, no rule sends.
    sweeps=(Sweep("send", "hourly", _send, while_off=False),),
)
