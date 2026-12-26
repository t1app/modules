"""The forms' entry in the module catalogue. Off by default: while it is off
the visitors' API answers 404 and the kit's forms show nothing."""

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from takeone_core.contracts.declaration import (
    Assistant,
    Data,
    Doors,
    Limit,
    ModuleDeclaration,
    Setting,
    Settings,
    text_beside,
)
from takeone_core.contracts.modules import Sweep

from . import export, owner
from .capabilities import SETTINGS, VIEW
from .limits import DEFAULT_FILE_BYTES, FILE_BYTES, KEEP_MONTHS, KEEP_MONTHS_MAX

NOT_AN_EMAIL = "Write one email address, or leave it empty for your own."


def _validate(old: dict, new: dict) -> str | None:
    if new["email"]:
        try:
            validate_email(new["email"])
        except ValidationError:
            return NOT_AN_EMAIL
    return None


def _site_routers():
    from .api.site import router

    return [router]


def _content():
    from .content import ANSWERS

    return (ANSWERS,)


FORMS = ModuleDeclaration(
    module="forms",
    title="Forms",
    description="Visitors write to you with the forms of your website",
    adds=(
        "A contact form, and any other: a price request, a sign-up, an application with a CV",
        "Every answer by email and in Admin",
    ),
    settings=Settings(
        view_capability=VIEW,
        validate=_validate,
        fields=(
            Setting(
                "email",
                "text",
                "",
                "Send answers to",
                "The address that gets an email for each answer. Empty: the one you sign in with.",
                SETTINGS,
                max_length=254,
            ),
            Setting(
                "keep_months",
                "int",
                KEEP_MONTHS,
                "Keep answers for (months)",
                "Older answers are deleted with their files. Keep them only as long as you need "
                "them: they are other people's data.",
                SETTINGS,
                min=1,
                max=KEEP_MONTHS_MAX,
            ),
            Setting(
                "proof",
                "bool",
                False,
                "Make mass sending expensive",
                "A visitor's browser works for a second or two before a form is sent, longer on an "
                "old phone. Switch it on when machines flood your forms.",
                SETTINGS,
            ),
        ),
        limits=(Limit(FILE_BYTES, "Files a day", "bytes", DEFAULT_FILE_BYTES),),
    ),
    content=_content,
    doors=Doors(site=_site_routers),
    data=Data(
        export=export.tables,
        delete=owner.delete_all,
        stays={
            "SentFile": "Which file belongs to an answer; the files stay on this server, and the "
            "answer still says their names. Save the ones you need in Admin first.",
        },
    ),
    assistant=Assistant(guide=lambda: text_beside(__file__, "guide.md")),
    # With the module off and on a suspended website too: what is over is personal data.
    sweeps=(Sweep("forget", "daily", owner.forget, suspended=True),),
)
