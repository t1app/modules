"""What the owner does with the answers: the list, one of them, its files, marking and deleting; and
what ends by itself (`forget`). Every rule about it is here, and every function checks its
capability."""

from collections.abc import Iterable
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet
from django.utils import timezone
from takeone_core.capabilities import Actor, require
from takeone_core.contracts import files
from takeone_core.contracts.content import Attachment, Done, ListQuery
from takeone_core.contracts.modules import values
from takeone_core.refusals import Refused
from takeone_core.rows import page_at, row_ids

from .capabilities import DELETE, MARK, VIEW
from .limits import DAY
from .models import Answer, Form, SentFile

NEW, READ = "new", "read"
WITHIN = {"day": 1, "week": 7, "month": 30, "year": 365}  # days, of the filter by time

NO_ANSWER = "This answer doesn't exist (it may have been deleted)."
NO_FILE = "This file doesn't exist (it may have been deleted)."
NONE_NEW = "There is nothing new to mark as read."
NONE_READ = "There is nothing read to mark as new."


def _with_ids(ids: Iterable[str]) -> QuerySet[Answer]:
    """The answers these ids name; an id that names none is passed over."""
    return Answer.objects.filter(pk__in=row_ids(ids))


def _listed(answer: Answer) -> dict:
    first = next((p["text"] for p in answer.parts if p["text"] not in _who(answer)), "")
    return {
        "id": str(answer.pk),
        "who": answer.name or answer.email or answer.phone,
        "first": first.partition("\n")[0].rstrip(),
        "form": answer.form.name,
        "status": NEW if answer.read_at is None else READ,
        "created_at": answer.created_at.isoformat(),
    }


def _who(answer: Answer) -> tuple[str, str, str]:
    return answer.name, answer.email, answer.phone


def _whole(answer: Answer) -> dict:
    return _listed(answer) | {
        "first": "",  # only for the list
        "answers": answer.parts,
        "files": [
            {"id": str(file.pk), "name": file.name, "size": file.size}
            for file in answer.sent_files.order_by("pk")
        ],
        "email": answer.email,
        "phone": answer.phone,
        "page": answer.page,
    }


def answered_forms() -> QuerySet[Form]:
    """The forms that have an answer now, by name."""
    return Form.objects.filter(Exists(Answer.objects.filter(form=OuterRef("pk")))).order_by(
        "name", "pk"
    )


def list_answers(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    """The newest first."""
    require(actor, VIEW)
    found = Answer.objects.select_related("form").order_by("-pk")
    if q := query.q:
        found = found.filter(words__icontains=q)
    if status := query.filters.get("status"):
        found = found.filter(read_at__isnull=status == NEW)
    if form := query.filters.get("of"):
        found = found.filter(form__prefix=form)
    if within := query.filters.get("within"):
        found = found.filter(created_at__gte=timezone.now() - timedelta(days=WITHIN[within]))
    total = found.count()
    return [_listed(a) for a in found[page_at(query.page, query.per_page, total=total).rows]], total


def get_answer(actor: Actor, id: str) -> dict:
    require(actor, VIEW)
    answer = _with_ids([id]).select_related("form").first()
    if answer is None:
        raise Refused("not_found", NO_ANSWER)
    return _whole(answer)


def get_file(actor: Actor, id: str, file: str) -> Attachment:
    """One of the answer's files, to be saved."""
    require(actor, VIEW)
    ids = {"answer__in": row_ids([id]), "pk__in": row_ids([file])}
    found = SentFile.objects.filter(**ids).first()
    try:
        if found is None or found.file_id is None:
            raise files.FileGone
        return Attachment(found.name, files.open_file(found.file_id))
    except files.FileGone:
        raise Refused("not_found", NO_FILE) from None


def count_new(actor: Actor) -> int:
    require(actor, VIEW)
    return Answer.objects.filter(read_at=None).count()


def mark_read(actor: Actor, ids: list[str]) -> Done:
    require(actor, MARK)
    count = _with_ids(ids).filter(read_at=None).update(read_at=timezone.now())
    if not count:
        raise Refused("invalid", NONE_NEW)
    return Done(count)


def mark_new(actor: Actor, ids: list[str]) -> Done:
    require(actor, MARK)
    count = _with_ids(ids).exclude(read_at=None).update(read_at=None)
    if not count:
        raise Refused("invalid", NONE_READ)
    return Done(count)


def delete_answers(actor: Actor, ids: list[str]) -> Done:
    """For good, with their files."""
    require(actor, DELETE)
    return Done(_delete(_with_ids(ids)))


@transaction.atomic
def _delete(answers: QuerySet[Answer]) -> int:
    ids = list(answers.select_for_update().values_list("pk", flat=True))
    _drop_files(SentFile.objects.filter(answer__in=ids))
    Answer.objects.filter(pk__in=ids).delete()
    return len(ids)


def _drop_files(rows: QuerySet[SentFile]) -> None:
    """The rows now, the files themselves when the transaction commits."""
    files.drop(rows.exclude(file_id=None).values_list("file_id", flat=True))
    rows.delete()


@transaction.atomic
def delete_all() -> None:
    _drop_files(SentFile.objects.all())
    Answer.objects.all().delete()
    Form.objects.all().delete()


def _months_before(now: datetime, months: int) -> datetime:
    """The same day so many months before; the 28th for one that not every month has."""
    years, month = divmod(now.year * 12 + now.month - 1 - months, 12)
    return now.replace(year=years, month=month + 1, day=min(now.day, 28))


def forget() -> None:
    """The daily sweep: the answers older than the owner keeps them, with their files; and what is
    left of files that no form named, once they no longer count (visitors.send_file)."""
    now = timezone.now()
    _delete(
        Answer.objects.filter(created_at__lt=_months_before(now, values("forms")["keep_months"]))
    )
    with transaction.atomic():
        _drop_files(
            SentFile.objects.filter(answer=None, created_at__lt=now - timedelta(seconds=DAY))
        )
