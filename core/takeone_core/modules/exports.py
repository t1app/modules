"""Delivers a module's data, which the module only describes (takeone_core.contracts.exports,
the functions a door calls): one zip with a CSV per table, or one table's CSV.

- **Access.** The export's capability and the capability of every table in it, checked when
  asked, before a byte is sent; again by the job, for the starter as they are then; and again
  for each look at a prepared export and its file, for that export's own tables. A zip is
  refused whole: a table is never left out silently.
- **While the module is off** it all works: an owner needs the data before deleting it. A door
  whose downloads need the module on checks that itself (the shop's).
- **This website only**, even when a door reads the stream after it left the website's
  schema (the key door does): each page is read inside the website the export was asked in,
  and the schema is put back before the page is handed on. Pages are separate reads, not
  one snapshot. Prepared exports live in the website's schema: another website's id names
  nothing.
- **Formula-safe.** A header, a text or a list starting with `=`, `+`, `-`, `@`, tab or CR gets a
  leading `'` (`safe_cell`), so a spreadsheet shows it instead of running it. The shop's
  reader (`columns.unescape`) drops it again. Numbers and money are never formulas and go
  out as they are.
- **Small ones** are sent in the request, a page at a time. When a table says it is
  `large()`, the export is recorded and written by a job (imports queue): to a local file,
  then to private storage (takeone_core.private), and only then it is ready. Asked again by
  the same starter while it is prepared, it is the same export.
- **Ready ones** can be downloaded for KEEP, only while the stored file is complete. The
  file is deleted by private storage's own expiry; `expire_exports` marks them expired and
  fails the ones preparing longer than STUCK_AFTER (a job cut off by a deploy). Each export
  asks for it (tenancy.visits); a daily round is the net.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import tempfile
import time
import zipfile
from collections.abc import Iterator
from datetime import date, datetime, timedelta

from django.core.files import File
from django.db import transaction
from django.db.models import Min, Q
from django.utils import timezone

from takeone_core.capabilities import (
    Actor,
    CapabilityDenied,
    StarterGone,
    actor_again,
    require,
    starter_of,
)
from takeone_core.contracts.declaration import declaration
from takeone_core.contracts.exports import (
    Column,
    Download,
    Export,
    ExportRefused,
    Prepared,
    Table,
)
from takeone_core.money import CURRENCIES, format_amount
from takeone_core.private import store
from takeone_core.rows import MAX_ID
from takeone_core.tenancy import visits
from takeone_core.tenancy.context import current_tenant, tenant_context

from .models import ModuleExport

logger = logging.getLogger("takeone.modules")

AREA = "exports"  # in private storage (registered by ModulesConfig.ready)
EXPIRE = "exports.expire"  # the sweep an export asks for (registered there too)
KEEP = timedelta(hours=24)  # how long a ready export can be downloaded
STUCK_AFTER = timedelta(hours=6)  # still preparing then: its job was cut off
CHUNK = 64 * 1024

BOM = "﻿"  # each CSV starts with it: Excel then reads the file as UTF-8
LIST_SEPARATOR = "|"
CSV_TYPE = "text/csv; charset=utf-8"
ZIP_TYPE = "application/zip"

NO_WEBSITE = "There's no website to export from."
NO_EXPORT_OFFERED = "This module has no data to download."
NO_EXPORT = "This export doesn't exist."
NOT_READY = "This export is still being prepared. Try again in a moment."
EXPIRED = "This export's download has expired. Export again."
INCOMPLETE = "This export's file is incomplete. Export again."
FAILED = "Something went wrong preparing this export. Export again."
STUCK = "This export took too long and was stopped. Export again."
KEY_REVOKED = "The API key that asked for this export was revoked."

# The OWASP set. The full-width look-alikes (U+FF1D, FF0B, FF0D, FF20) are left as they are
# on purpose: LibreOffice doesn't run them as formulas, Excel converting them is unconfirmed
# (reported for some East Asian input setups only), and escaping them would need the shop's
# `columns.unescape` changed in lockstep.
_FORMULA = re.compile(r"^[=+\-@\t\r]")


# --- The CSV -------------------------------------------------------------------------------


def safe_cell(text: str) -> str:
    """`text` with a leading `'` when a spreadsheet would read it as a formula."""
    return "'" + text if _FORMULA.match(text) else text


def _cell(column: Column, row: dict) -> str:
    value = row.get(column.key)
    if value is None:
        return ""
    match column.kind:
        case "text" if isinstance(value, str):
            return safe_cell(value)
        case "list" if not isinstance(value, str):
            return safe_cell(LIST_SEPARATOR.join(value))
        case "number" if type(value) is int:
            return str(value)
        case "money" if type(value) is int:
            return _amount(value, row.get(column.currency_key))
        case "bool" if isinstance(value, bool):
            return "yes" if value else "no"
        case "datetime" if isinstance(value, datetime):
            return value.isoformat()
        case "date" if isinstance(value, date) and not isinstance(value, datetime):
            return value.isoformat()
    raise TypeError(f"column {column.key}: a {type(value).__name__} is no {column.kind}")


def _amount(minor: int, currency: str | None) -> str:
    """A plain decimal. How many decimals an unknown currency has can't be told, so its
    amount goes out as it is stored and says so: one odd row never stops the download."""
    if currency in CURRENCIES:
        return format_amount(minor, currency)
    return safe_cell(f"{minor} {currency or '?'} (minor units)")


def _csv_text(rows: list[list[str]]) -> str:
    """Rows as CSV text, every cell quoted (so a reader that guesses the delimiter always
    finds the comma, whatever the texts hold)."""
    out = io.StringIO()
    csv.writer(out, quoting=csv.QUOTE_ALL).writerows(rows)
    return out.getvalue()


def _pages(tenant, table: Table) -> Iterator[tuple[int, bytes]]:
    """The table's file, a page at a time: how many rows, and their bytes. The first is
    the byte-order mark and the header."""
    with tenant_context(tenant):
        columns = (*table.columns, *(table.more() if table.more else ()))
    keys = {column.key for column in table.columns}  # one of `more` is only in some rows
    header = [safe_cell(column.label) for column in columns]
    yield 0, (BOM + _csv_text([header])).encode("utf-8")
    after, more = None, True
    while more:
        with tenant_context(tenant):
            rows, after = table.rows(after)
            if missing := {key for row in rows for key in keys - row.keys()}:
                raise KeyError(f"{table.name}: rows without {sorted(missing)}")
            cells = [[_cell(column, row) for column in columns] for row in rows]
        more = after is not None
        if cells:
            yield len(cells), _csv_text(cells).encode("utf-8")


def _write_csv(tenant, table: Table, out) -> int:
    """The table's file into the binary file `out`; how many rows."""
    written = 0
    for rows, data in _pages(tenant, table):
        out.write(data)
        written += rows
    return written


def _write_zip(tenant, tables: tuple[Table, ...], out) -> int:
    """One CSV per table, zipped into the binary file `out`; how many rows in all."""
    written = 0
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for table in tables:
            entry = zipfile.ZipInfo(table.file_name, time.localtime()[:6])
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o600 << 16
            with archive.open(entry, "w", force_zip64=True) as member:  # over 2 GB too
                written += _write_csv(tenant, table, member)
    return written


# --- Asking for one ------------------------------------------------------------------------


def _offered(module: str) -> Export:
    try:
        export = declaration(module).data.export
    except KeyError:
        export = None
    if export is None:
        raise ExportRefused("not_found", NO_EXPORT_OFFERED)
    return export()


def _checked(actor: Actor, module: str, table: str) -> tuple[object, tuple[Table, ...]]:
    """The website to read and the tables the actor asked for (all of them, or the one
    named), once every check passed."""
    tenant = current_tenant()
    if tenant is None:  # the platform's own schema: read nothing
        raise ExportRefused("not_found", NO_WEBSITE)
    export = _offered(module)
    tables = tuple(t for t in export.tables if table in ("", t.name))
    if not tables:
        raise ExportRefused("not_found", NO_EXPORT_OFFERED)
    require(actor, export.capability)
    for each in tables:
        if each.capability:
            require(actor, each.capability)
    return tenant, tables


def _named(tenant, module: str, table: str) -> tuple[str, str]:
    """The download's file name and content type."""
    if table:
        return f"{table}.csv", CSV_TYPE
    return f"{tenant.slug}-{module}.zip", ZIP_TYPE


def start(actor: Actor, module: str, table: str | None = None) -> Download | Prepared:
    """contracts.exports.start."""
    table = table or ""
    tenant, tables = _checked(actor, module, table)
    if not any(each.large is not None and each.large() for each in tables):
        name, kind = _named(tenant, module, table)
        if table:
            return Download(name, kind, (data for _, data in _pages(tenant, tables[0])))
        buf = io.BytesIO()
        _write_zip(tenant, tables, buf)
        return Download(name, kind, [buf.getvalue()])
    asked = {"module": module, "table": table, "starter": starter_of(actor)}
    open_one = ModuleExport.objects.filter(
        status=ModuleExport.Status.PREPARING,
        created_at__gte=timezone.now() - STUCK_AFTER,
        **asked,
    ).first()
    if open_one is not None:
        return _prepared(open_one)
    with transaction.atomic():
        made = ModuleExport.objects.create(**asked)
        visits.ask(EXPIRE, made.created_at + STUCK_AFTER)
    from .jobs import write_module_export

    write_module_export.defer(schema_name=tenant.schema_name, export_id=made.pk)
    return _prepared(made)


# --- A prepared one ------------------------------------------------------------------------


def _prepared(found: ModuleExport) -> Prepared:
    """As it is now: a ready one past its time shows as expired."""
    late = found.status == ModuleExport.Status.READY and found.expires_at <= timezone.now()
    return Prepared(
        id=found.pk,
        module=found.module,
        table=found.table,
        status="expired" if late else str(found.status),
        rows=found.rows,
        size=found.size,
        failure=found.failure,
        created_at=found.created_at,
        expires_at=found.expires_at,
    )


def _found(actor: Actor, module: str, export_id: int) -> tuple[object, ModuleExport]:
    """The website and the export, for an actor who may have what is in it."""
    require(actor, _offered(module).capability)
    found = None
    if isinstance(export_id, int) and 0 < export_id <= MAX_ID:
        found = ModuleExport.objects.filter(pk=export_id, module=module).first()
    if found is None:
        raise ExportRefused("not_found", NO_EXPORT)
    tenant, _ = _checked(actor, module, found.table)
    return tenant, found


def get(actor: Actor, module: str, export_id: int) -> Prepared:
    """contracts.exports.get."""
    return _prepared(_found(actor, module, export_id)[1])


def open_file(actor: Actor, module: str, export_id: int) -> Download:
    """contracts.exports.open_file."""
    tenant, found = _found(actor, module, export_id)
    status = _prepared(found).status
    if status == "preparing":
        raise ExportRefused("not_ready", NOT_READY)
    if status == "failed":
        raise ExportRefused("invalid", found.failure or FAILED)
    if status == "expired":
        raise ExportRefused("not_found", EXPIRED)
    try:
        content = store.open(found.file_id)
    except store.PrivateFileGone:
        raise ExportRefused("invalid", INCOMPLETE) from None
    return Download(*_named(tenant, module, found.table), content)


# --- The job -------------------------------------------------------------------------------


def _fail(export_id: int, message: str) -> None:
    ModuleExport.objects.filter(pk=export_id, status=ModuleExport.Status.PREPARING).update(
        status=ModuleExport.Status.FAILED, failure=message[:500], finished_at=timezone.now()
    )


def write(export_id: int) -> None:
    """The `write_module_export` job: the file, then (only then) the export ready."""
    found = ModuleExport.objects.filter(pk=export_id, status=ModuleExport.Status.PREPARING).first()
    if found is None:
        return
    stored = None
    try:
        actor = actor_again(found.starter)
        tenant, tables = _checked(actor, found.module, found.table)
        with tempfile.TemporaryFile("w+b") as raw:
            if found.table:
                rows = _write_csv(tenant, tables[0], raw)
            else:
                rows = _write_zip(tenant, tables, raw)
            now = timezone.now()
            name, _ = _named(tenant, found.module, found.table)
            stored = store.save(AREA, name, File(raw), expires=now + KEEP)
        done = _finish(export_id, rows, stored, now)
    except StarterGone:
        return _fail(export_id, KEY_REVOKED)
    except (CapabilityDenied, ExportRefused) as refused:  # they can't any more
        return _fail(export_id, refused.message)
    except Exception:
        logger.exception("module export %s failed", export_id)
        _fail(export_id, FAILED)
        done = False
    if not done and stored is not None:
        store.delete(stored.pk)


def _finish(export_id: int, rows: int, stored, now) -> bool:
    """Mark the export ready; False when the sweep ended it meanwhile."""
    with transaction.atomic():
        found = ModuleExport.objects.select_for_update().filter(pk=export_id).first()
        if found is None or found.status != ModuleExport.Status.PREPARING:
            return False
        found.status = ModuleExport.Status.READY
        found.rows, found.size, found.file_id = rows, stored.size, stored.pk
        found.finished_at, found.expires_at = now, stored.expires
        found.save(update_fields=["status", "rows", "size", "file_id", "finished_at", "expires_at"])
        visits.ask(EXPIRE, found.expires_at)
    return True


def delete_exports(module: str) -> None:
    """Delete the module's prepared exports, and their files once the current transaction
    commits (its data is being deleted). One still being written finds its row gone and
    deletes its own file."""
    found = ModuleExport.objects.select_for_update().filter(module=module)
    store.delete_on_commit([each.file_id for each in found if each.file_id is not None])
    found.delete()


def expire_exports(now=None) -> int:
    """Mark this website's ready exports past their time as expired and fail the ones
    preparing longer than STUCK_AFTER; how many. Their files are deleted by private
    storage's own expiry, at the same time (`store.expire`)."""
    now = now or timezone.now()
    ended = ModuleExport.objects.filter(
        status=ModuleExport.Status.READY, expires_at__lte=now
    ).update(status=ModuleExport.Status.EXPIRED)
    stuck = ModuleExport.objects.filter(
        status=ModuleExport.Status.PREPARING, created_at__lt=now - STUCK_AFTER
    )
    return ended + stuck.update(status=ModuleExport.Status.FAILED, failure=STUCK, finished_at=now)


def expire_and_next() -> datetime | None:
    """`expire_exports`, and when this website's next export ends."""
    expire_exports()
    status = ModuleExport.Status
    left = ModuleExport.objects.aggregate(
        expires=Min("expires_at", filter=Q(status=status.READY)),
        started=Min("created_at", filter=Q(status=status.PREPARING)),
    )
    times = [left["expires"], left["started"] and left["started"] + STUCK_AFTER]
    return min((time for time in times if time is not None), default=None)
