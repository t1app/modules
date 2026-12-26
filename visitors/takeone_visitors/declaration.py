"""The visitors module's entry in the module catalogue. Off by default. Its settings are a
switch for each way to sign in (`methods`), and the account page's address (`account_prefix`,
prepared.py), which core reserves for it. Its data download is visitors.csv; deleting its data
removes every visitor, identity and session, and all that the methods keep. It tells the client
book of each new visitor with an email (`visitors.signed_up`, service.sign_in)."""

from __future__ import annotations

from django.db import transaction
from takeone_core.contracts.declaration import (
    Assistant,
    Data,
    Doors,
    ModuleDeclaration,
    Setting,
    Settings,
    Website,
    text_beside,
)
from takeone_core.contracts.exports import IN_REQUEST_MAX, Column, Export, Table, page
from takeone_core.contracts.happenings import Kind
from takeone_core.contracts.modules import Sweep
from takeone_core.contracts.visitors import visitors_removed

from . import methods, prepared, service
from .capabilities import MANAGE, VIEW
from .models import Identity, Visitor, VisitorSession

COLUMNS = (
    Column("email", "email", "text"),
    Column("name", "name", "text"),
    Column("created", "created", "datetime"),
    Column("last_sign_in", "last_sign_in", "datetime"),
)


def _visitors(after):
    """The visitors, in the order they joined."""
    found, after = page(Visitor.objects.all(), after, "created", "pk")
    return [{c.key: getattr(v, c.key) for c in COLUMNS} for v in found], after


def _export() -> Export:
    return Export(
        capability=VIEW,
        tables=(
            Table(
                "visitors",
                "Visitors",
                COLUMNS,
                _visitors,
                large=lambda: Visitor.objects.count() > IN_REQUEST_MAX,
                models=("Visitor",),
            ),
        ),
        private={
            "Identity": "How a visitor signs in: by which method.",
            "VisitorSession": "A secret: a signed-in browser's token hash.",
            **{model: why for m in methods.installed() for model, why in m.private.items()},
        },
    )


def delete_all() -> None:
    """Delete every visitor, identity and session, and all that the methods keep."""
    with transaction.atomic():
        visitor_ids = tuple(Visitor.objects.values_list("pk", flat=True))
        if visitor_ids:  # before the delete, so the ids are known whatever it deletes first
            visitors_removed.send(sender=Visitor, visitor_ids=visitor_ids)
        VisitorSession.objects.all().delete()
        Identity.objects.all().delete()
        Visitor.objects.all().delete()
        for method in methods.installed():
            method.delete_all()


def _delete_expired() -> None:
    """The sweep: expired sessions, and what each method has that is over."""
    service.sweep()
    for method in methods.installed():
        method.delete_expired()


def _site_routers():
    from .api.site import router

    return [router, *(method.router() for method in methods.installed())]


def _content():
    from .content import VISITORS as visitors

    return (visitors,)


VISITORS = ModuleDeclaration(
    module="visitors",
    title="Visitor sign-in",
    description="Visitors sign in to your website with their email",
    adds=(
        "Sign-in with a code by email, with a password, or both",
        "A list of your website's visitors",
    ),
    settings=Settings(
        view_capability=VIEW,
        fields=(
            *(method.setting for method in methods.installed()),
            Setting(
                "account_prefix",
                "prefix",
                "account",
                "Account page address",
                "Visitors sign in and see their profile at this address (/account/).",
                MANAGE,
            ),
        ),
    ),
    content=_content,
    doors=Doors(site=_site_routers),
    website=Website(prepared_pages=prepared.pages),
    data=Data(
        export=_export,
        delete=delete_all,
        stays={
            "VisitorSession": "A secret of a browser signed in here: one signs in again there.",
            **{model: why for m in methods.installed() for model, why in m.stays.items()},
        },
    ),
    assistant=Assistant(guide=lambda: text_beside(__file__, "guide.md")),
    # With the module off and on a suspended website too: what expired is personal data.
    happenings=(Kind(service.SIGNED_UP, "A visitor signed up"),),
    sweeps=(Sweep("delete_expired", "daily", _delete_expired, suspended=True),),
)
