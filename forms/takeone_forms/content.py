"""What the owner manages of the forms, in the panel and through the API: the answers
(takeone_core.contracts.content). What is done with them is in owner.py."""

from takeone_core.contracts.content import Action, Can, Choice, Column, ContentType, Field, Filter

from . import owner
from .capabilities import DELETE, MARK, VIEW

STATUSES = (Choice(owner.NEW, "New", "info"), Choice(owner.READ, "Read"))
WITHIN = (
    Choice("day", "The last 24 hours"),
    Choice("week", "The last 7 days"),
    Choice("month", "The last 30 days"),
    Choice("year", "The last 365 days"),
)


def _forms() -> tuple[Choice, ...]:
    return tuple(Choice(form.prefix, form.name) for form in owner.answered_forms())


ANSWERS = ContentType(
    key="answers",
    one="answer",
    many="Answers",
    title_field="who",
    table="answers",
    empty="No answers yet. What visitors send with the forms of your website appears here.",
    search=True,
    fields=(
        Field(key="who", kind="text", label="From", read_only=True),
        Field(key="answers", kind="pairs", label="What they wrote"),
        Field(
            key="files",
            kind="files",
            label="Files",
            help="From a visitor, and not checked for viruses. Open only what you expected.",
        ),
        Field(
            key="email",
            kind="text",
            label="Email",
            copy=True,
            mail=True,
            read_only=True,
            aside=True,
        ),
        Field(key="phone", kind="text", label="Phone", copy=True, read_only=True, aside=True),
        Field(key="form", kind="text", label="Form", read_only=True, aside=True),
        Field(key="created_at", kind="datetime", label="Received", read_only=True, aside=True),
        Field(key="page", kind="text", label="Sent from", read_only=True, aside=True),
        Field(
            key="status",
            kind="choice",
            label="Status",
            choices=STATUSES,
            read_only=True,
            aside=True,
        ),
        Field(key="first", kind="text", label="First answer", read_only=True, aside=True),
    ),
    columns=(
        Column(key="who", under="first"),
        Column(key="form", minor=True),
        Column(key="status"),
        Column(key="created_at"),
    ),
    filters=(
        Filter(key="of", label="All forms", choices=_forms),
        Filter(key="status", label="New and read", choices=STATUSES),
        Filter(key="within", label="Any time", choices=WITHIN),
    ),
    view=Can(VIEW, owner.list_answers),
    get=owner.get_answer,
    file=owner.get_file,
    delete=Can(DELETE, owner.delete_answers),
    actions=(
        Action(
            key="mark-read",
            label="Mark as read",
            can=Can(MARK, owner.mark_read),
            when=("status", (owner.NEW,)),
            bulk=True,
        ),
        Action(
            key="mark-new",
            label="Mark as new",
            can=Can(MARK, owner.mark_new),
            when=("status", (owner.READ,)),
            bulk=True,
        ),
    ),
    on_open="mark-read",
    attention=owner.count_new,
)
