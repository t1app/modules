"""The content API: one set of routes for the content types of every module, built from their
descriptions (takeone_core.contracts.content). Each door of the owner's mounts it under its own
prefix for a website: the app's (takeone_platform.api.core) and the keys' (takeone_server.key_api).

A route reads the request, calls takeone_core.content.service, which does all the checking and
the work, and answers. What isn't there, or is hidden from who asks, answers 404. The exports
work while the module is off: an owner needs the data before deleting it.

Two things stay here because they are HTTP by nature: a photo's upload (its form, and its size
before anything reads it: photos.py) and the downloads (a file's headers, a streamed answer, 202
and an address while a big one is prepared; and an item's file, which a stranger may have sent).
Who may do them is asked of the service and of takeone_core.contracts.exports.

A change that is sent again with the same `Idempotency-Key` is done once
(takeone_core.content.once).

A GET never changes anything: what opening an item does (a message is read) is an action the
panel asks for (`ContentType.on_open`)."""

import re
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote

from django.http import FileResponse, HttpRequest, HttpResponse, StreamingHttpResponse
from ninja import Body, File, Router, Schema, Status, UploadedFile
from ninja.decorators import decorate_view

from takeone_core.capabilities import Actor
from takeone_core.contracts import exports
from takeone_core.contracts.content import Attachment
from takeone_core.contracts.exports import Download, Prepared

from . import photos, service
from .once import of_http


class IdsIn(Schema):
    ids: list[str] = []


class ActionIn(IdsIn):
    """`inputs`: what the action asks for, by key (`Action.inputs`)."""

    inputs: dict[str, Any] = {}


class MoveIn(Schema):
    id: str
    direction: Literal["up", "down"]


class ExportOut(Schema):
    """A big download being prepared. `download`: the address of its file, while it is ready."""

    id: int
    module: str
    status: str  # preparing, ready, failed or expired
    failure: str
    created_at: datetime
    expires_at: datetime | None
    download: str | None


def _file(download: Download, response: HttpResponse) -> HttpResponse:
    response["Content-Type"] = download.content_type
    response["Content-Disposition"] = f'attachment; filename="{download.file_name}"'
    response["Cache-Control"] = "no-store"
    return response


def _attached(file: Attachment) -> HttpResponse:
    """A file to be saved: no browser shows it, guesses what it is, or runs what is in it."""
    response = FileResponse(file.content, content_type="application/octet-stream")
    plain = re.sub(r"[^A-Za-z0-9._ -]", "_", file.name)
    whole = quote(file.name, safe="")
    response["Content-Disposition"] = f"attachment; filename=\"{plain}\"; filename*=UTF-8''{whole}"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    response["Cache-Control"] = "no-store"
    return response


def _export_out(request: HttpRequest, module: str, found: Prepared) -> dict:
    root = request.path.rpartition(f"/content/{module}/")[0]
    file = f"{root}/content/{module}/export/{found.id}/file"
    return {
        "id": found.id,
        "module": found.module,
        "status": found.status,
        "failure": found.failure,
        "created_at": found.created_at,
        "expires_at": found.expires_at,
        "download": file if found.status == "ready" else None,
    }


def build(
    prefix: str,
    actor_of: Callable[[HttpRequest], Actor],
    *,
    signed_in: Callable[[HttpRequest], object] | None = None,
) -> Router:
    """The routes under a door's `prefix` for a website ("/sites/{name}"), where `actor_of`
    says who acts, and `signed_in` is the door's auth when that reads the headers alone
    (photos.size_first). The routes with a fixed word come before those with an item's id."""
    router = Router(tags=["content"])
    content = f"{prefix}/content"
    module_path = f"{content}/{{module}}"
    type_path = f"{module_path}/{{type}}"

    @router.get(content)
    def describe_content(request, name: str):
        """The modules that are on and their content types, as far as the actor may use them."""
        return service.describe(actor_of(request))

    # --- Downloads -------------------------------------------------------------------------

    def exported(request, module: str, table: str | None):
        made = exports.start(actor_of(request), module, table)
        if isinstance(made, Prepared):
            return Status(202, _export_out(request, module, made))
        if table is None:
            return _file(made, HttpResponse(made.content))
        return _file(made, StreamingHttpResponse(made.content))

    @router.get(f"{module_path}/export", response={202: ExportOut})
    def export_content(request, name: str, module: str):
        """All of the module's data as one zip; a big one is prepared: 202."""
        return exported(request, module, None)

    @router.get(f"{module_path}/export/{{int:number}}", response=ExportOut)
    def get_content_export(request, name: str, module: str, number: int):
        """A download being prepared, of the module or of one content type."""
        return _export_out(request, module, exports.get(actor_of(request), module, number))

    @router.get(f"{module_path}/export/{{int:number}}/file")
    def download_content_export(request, name: str, module: str, number: int):
        opened = exports.open_file(actor_of(request), module, number)
        return _file(opened, FileResponse(opened.content))

    @router.get(f"{type_path}/export", response={202: ExportOut})
    def export_type(request, name: str, module: str, type: str):
        """The content type's table as a CSV; a big one is prepared: 202."""
        return exported(request, module, service.table_of(actor_of(request), module, type))

    # --- Items -----------------------------------------------------------------------------

    @router.get(type_path)
    def list_items(request, name: str, module: str, type: str):
        return service.list_(actor_of(request), module, type, request.GET)

    @router.post(type_path)
    def add_item(request, name: str, module: str, type: str, data: Body[dict[str, Any]]):
        return service.add(actor_of(request), module, type, data, request=of_http(request))

    @router.post(f"{type_path}/delete")
    def delete_items(request, name: str, module: str, type: str, data: IdsIn):
        return service.delete(actor_of(request), module, type, data.ids, request=of_http(request))

    @router.post(f"{type_path}/move", response={204: None})
    def move_item(request, name: str, module: str, type: str, data: MoveIn):
        actor, sent = actor_of(request), of_http(request)
        service.move(actor, module, type, data.id, data.direction, request=sent)
        done = HttpResponse(status=204)  # no body, and so no JSON content type
        done["Cache-Control"] = "no-store"
        return done

    @router.post(f"{type_path}/do/{{action}}")
    def do_action(request, name: str, module: str, type: str, action: str, data: ActionIn):
        actor, sent = actor_of(request), of_http(request)
        return service.do(actor, module, type, action, data.ids, data.inputs, request=sent)

    @router.post(f"{type_path}/photos")
    @decorate_view(photos.size_first(signed_in))
    def add_photo(request, name: str, module: str, type: str, file: File[UploadedFile]):
        """One photo (the part `file` of a form) for an item that isn't saved yet."""
        service.may_send_photo(actor_of(request), module, type)
        return photos.store(file)

    @router.get(f"{type_path}/{{id}}")
    def get_item(request, name: str, module: str, type: str, id: str):
        return service.get(actor_of(request), module, type, id)

    @router.get(f"{type_path}/{{id}}/files/{{file}}")
    def get_file(request, name: str, module: str, type: str, id: str, file: str):
        """One of the item's files, to be saved."""
        return _attached(service.file_of(actor_of(request), module, type, id, file))

    @router.patch(f"{type_path}/{{id}}")
    def edit_item(request, name: str, module: str, type: str, id: str, data: Body[dict[str, Any]]):
        return service.edit(actor_of(request), module, type, id, data, request=of_http(request))

    return router
