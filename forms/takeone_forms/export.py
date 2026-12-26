"""The answers as a table (takeone_core.contracts.exports): a row for each, and a column for each
question that the website's forms have asked, by its label. Two forms that ask the same share the
column; the column `form` tells them apart. Of a file there is its name."""

from takeone_core.contracts.exports import IN_REQUEST_MAX, Column, Export, Table, page

from .capabilities import VIEW
from .models import Answer
from .owner import answered_forms
from .visitors import in_columns

COLUMNS = (
    Column("created_at", "received_at", "datetime"),
    Column("form", "form", "text"),
    Column("page", "page", "text"),
    Column("read_at", "read_at", "datetime"),
)


def _questions() -> tuple[Column, ...]:
    asked = dict.fromkeys(q for form in answered_forms() for q in form.questions)
    return tuple(Column(_key(question), question, "text") for question in asked)


def _key(question: str) -> str:
    """No key of COLUMNS, whatever the question is called."""
    return f"? {question}"


def _answers(after):
    """The oldest first."""
    found, after = page(Answer.objects.select_related("form"), after, "pk")
    return [_row(answer) for answer in found], after


def _row(answer: Answer) -> dict:
    parts = in_columns([(part["label"], part["text"]) for part in answer.parts])
    return {
        "created_at": answer.created_at,
        "form": answer.form.name,
        "page": answer.page,
        "read_at": answer.read_at,
        **{_key(question): text for question, text in parts},
    }


def tables() -> Export:
    return Export(
        capability=VIEW,
        tables=(
            Table(
                "answers",
                "Answers",
                COLUMNS,
                _answers,
                large=lambda: Answer.objects.count() > IN_REQUEST_MAX,
                models=("Answer", "Form"),
                more=_questions,
            ),
        ),
        private={
            "SentFile": "The files are in Admin, with their answers; the table has their names."
        },
    )
