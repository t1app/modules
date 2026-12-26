"""A website taken along to a server of its owner's own ("Download my website"): what of its data
goes, how it is written, and how it is read back there. The platform writes with this
(takeone_platform.sites.download) and the open server reads (takeone_server.setup), so there is
one format.

- **Every model of a website goes, unless it is named with a reason**: a module's in its
  declaration (`Data.stays`), core's in STAYS. The versions don't go as rows: the published one
  is made anew there from its files and its pages (`takeone_server.setup`).
- **Ids stay the same**, so that an order keeps its number and what names it.
- **Who did something here is nobody there**: `is_somebody_here` fields are emptied.
- The files' names begin with the website's schema (`t/t_anna/…`), which a single website's
  server gives it too, from the same name (tenancy.slugs).

One file for each model, `<app label>.<Model>.jsonl`: a row a line, as Django's serializers put
it."""

import json
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path

from django.apps import apps
from django.core import serializers
from django.core.management.color import no_style
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, models, transaction

from takeone_core.contracts.declaration import declarations
from takeone_core.media.limits import UNTAKEN

FORMAT = 1  # raised when a zip of before can't be read any more

CORE = ("takeone_core.media", "takeone_core.themes", "takeone_core.modules")
CORE += ("takeone_core.notify", "takeone_core.private")
STAYS = {
    "takeone_media.MediaRendition": "Made again when somebody asks for it.",
    "takeone_themes.SiteTheme": "Its row is made there, with the website.",
    "takeone_themes.SiteVersion": "The published one is made anew there; older ones stay.",
    "takeone_modules.ApiKey": "A secret: one makes new keys there.",
    "takeone_modules.ModuleExport": "A download of here, gone within a day.",
    "takeone_modules.KeptAnswer": "What a program was answered here, kept for a day.",
    "takeone_notify.OutgoingEmail": "Sent from here; there it would be sent twice.",
    "takeone_private.PrivateFile": "Files of this server's work, each with a time to go.",
}


class CantRead(Exception):
    """The folder isn't a website of this format; the message is safe to show."""


class _Whole(DjangoJSONEncoder):
    """Django's cuts a time to milliseconds; a row comes back as it was."""

    def default(self, value):
        return value.isoformat() if isinstance(value, datetime) else super().default(value)


def _models() -> Iterator[tuple[type[models.Model], str]]:
    """Every model of core and the modules in a website's schema, and why it stays ("": it goes)."""
    configs = {config.name: config for config in apps.get_app_configs()}
    for name in CORE:
        for model in configs[name].get_models():
            yield model, STAYS.get(model._meta.label, "")
    for declared in declarations():
        config = configs.get(f"takeone_{declared.module}")
        for model in config.get_models() if config is not None else ():
            yield model, declared.data.stays.get(model.__name__, "")


def going() -> list[type[models.Model]]:
    return [model for model, stays in _models() if not stays]


def staying() -> dict[str, str]:
    return {model._meta.label: stays for model, stays in _models() if stays}


def is_somebody_here(field: models.Field) -> bool:
    """It holds the id of a person or an API key of this server, which is somebody else there."""
    return not field.is_relation and field.name.endswith(("user_id", "key_id"))


def _rows(model: type[models.Model]) -> models.QuerySet:
    found = model._default_manager.order_by("pk")
    if model._meta.label == "takeone_media.Media":
        return found.exclude(pool__in=UNTAKEN)  # photos nobody has taken into anything yet
    return found


def lines(model: type[models.Model]) -> Iterator[bytes]:
    """The model's rows of the current website, a line each."""
    nobody = [f.name for f in model._meta.concrete_fields if is_somebody_here(f)]
    for row in _rows(model).iterator(chunk_size=500):
        [data] = serializers.serialize("python", [row])
        data["fields"].update(dict.fromkeys(nobody))
        yield json.dumps(data, cls=_Whole, ensure_ascii=False).encode() + b"\n"


def stored_files() -> list[str]:
    """The names in the default storage of the files that go: the pictures' originals."""
    from takeone_core.media.models import Media

    return list(_rows(Media).values_list("file", flat=True))


def file_name(model: type[models.Model]) -> str:
    return f"{model._meta.label}.jsonl"


def read(folder: Path) -> int:
    """Put the rows of `folder` into this website's tables, which are empty; how many. All of
    them or none."""
    known = {file_name(model): model for model in going()}
    found = sorted(path for path in folder.glob("*.jsonl"))
    if unknown := [path.name for path in found if path.name not in known]:
        raise CantRead(
            f"This server doesn't know {', '.join(unknown)}. Install the modules' version that "
            "requirements.txt names."
        )
    count = 0
    with transaction.atomic():
        for path in found:
            count += _put(path, known[path.name])
        _next_ids([known[path.name] for path in found])
        connection.check_constraints()
    return count


def _put(path: Path, model: type[models.Model]) -> int:
    count = 0
    with path.open(encoding="utf-8") as file:
        for row in serializers.deserialize("python", _parsed(file)):
            if type(row.object) is not model:
                raise CantRead(f"{path.name} holds something else.")
            row.save()  # as it is: no field is set anew, no default manager asked
            count += 1
    return count


def _parsed(file: Iterable[str]) -> Iterator[dict]:
    for line in file:
        if line.strip():
            yield json.loads(line)


def _next_ids(filled: list[type[models.Model]]) -> None:
    """The rows brought their ids: the next new row takes one after them."""
    many = [f.remote_field.through for model in filled for f in model._meta.many_to_many]
    with connection.cursor() as cursor:
        for statement in connection.ops.sequence_reset_sql(no_style(), [*filled, *many]):
            cursor.execute(statement)
