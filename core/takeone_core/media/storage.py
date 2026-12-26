"""Where a business's files live: every key starts with `t/<schema_name>/`, in the media
storage and in the private one (takeone_core.private)."""

import re
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage, storages
from django.db import connection
from django.utils.functional import empty

PREFIX_RE = re.compile(r"^t/[a-z0-9_]+/$")
WRITERS = 16  # files on their way to the storage at once (settings: its connections)


def media_prefix() -> str:
    """`t/<schema>/` for the current business; refuses the platform (public) schema."""
    if settings.TAKEONE_TENANCY == "single":
        from takeone_core.tenancy.context import current_tenant

        schema_name = current_tenant().schema_name
    else:
        schema_name = connection.schema_name
    prefix = f"t/{schema_name}/"
    if schema_name == "public" or not PREFIX_RE.match(prefix):
        raise RuntimeError("Media can only be stored inside a business schema.")
    return prefix


def delete_prefix(prefix: str, storage=None) -> None:
    """Delete every stored file under `prefix` (a `t/<schema>/` prefix, nothing broader)."""
    if not PREFIX_RE.match(prefix):
        raise ValueError(f"Refusing to delete media prefix {prefix!r}.")
    delete_under(prefix, storage)


def _unwrapped(storage):
    """The storage behind a lazy one, set up when nothing has used it yet."""
    if getattr(storage, "_wrapped", None) is empty:
        storage._setup()
    return getattr(storage, "_wrapped", storage)


def _s3(storage):
    from storages.backends.s3 import S3Storage

    if not isinstance(storage, S3Storage):
        raise TypeError(f"Don't know how to list a prefix of {type(storage).__name__}.")
    return storage


def delete_under(prefix: str, storage=None) -> None:
    """Delete every stored file under `prefix`; callers check that the prefix is theirs."""
    storage = _unwrapped(storage or default_storage)
    if isinstance(storage, FileSystemStorage):
        shutil.rmtree(Path(storage.path(prefix)), ignore_errors=True)
        return
    storage = _s3(storage)
    storage.bucket.objects.filter(Prefix=storage._normalize_name(prefix)).delete()


def files_under(prefix: str, storage=None) -> Iterator[tuple[str, datetime]]:
    """Every stored file under `prefix` (ending in `/`): its name and when it was stored."""
    storage = _unwrapped(storage or default_storage)
    if isinstance(storage, FileSystemStorage):
        folder = Path(storage.path(prefix))
        for path in folder.rglob("*"):
            if path.is_file():
                modified = datetime.fromtimestamp(path.stat().st_mtime, UTC)
                yield prefix + path.relative_to(folder).as_posix(), modified
        return
    storage = _s3(storage)
    stored = storage._normalize_name(prefix)
    for found in storage.bucket.objects.filter(Prefix=stored):
        yield prefix + found.key[len(stored) :], found.last_modified


def write_new_files(files: dict[str, tuple[bytes, str]]) -> None:
    """Store `{name: (data, content type)}`, WRITERS at a time and one request each. The names
    are new: nothing is asked first, and one that is there is written over. When one fails, the
    rest is left out and the error raised; what was stored stays, for the caller to delete."""
    storage = _unwrapped(default_storage)
    if isinstance(storage, FileSystemStorage):

        def write(name: str, data: bytes, kind: str) -> None:
            storage._save(name, ContentFile(data))
    else:
        s3 = _s3(storage)
        bucket = s3.bucket  # made here, once: only its client is safe to share
        client = bucket.meta.client

        def write(name: str, data: bytes, kind: str) -> None:
            kept = {**s3.get_object_parameters(name), "ContentType": kind}
            client.put_object(Bucket=bucket.name, Key=s3._normalize_name(name), Body=data, **kept)

    with ThreadPoolExecutor(WRITERS) as pool:
        writing = [pool.submit(write, name, *file) for name, file in files.items()]
        try:
            for each in writing:
                each.result()
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise


def read_file(name: str) -> bytes | None:
    """A stored file, or None when there is none, in one request."""
    storage = _unwrapped(default_storage)
    if isinstance(storage, FileSystemStorage):
        try:
            with storage.open(name, "rb") as file:
                return file.read()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return None
    s3 = _s3(storage)
    bucket = s3.bucket
    client = bucket.meta.client
    try:
        found = client.get_object(Bucket=bucket.name, Key=s3._normalize_name(name))
    except client.exceptions.ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            return None
        raise
    return found["Body"].read()


def delete_tenant_files(sender, tenant, media_prefix, **kwargs) -> None:
    """tenant_deleted receiver: the business's schema is gone, so drop its files too, the
    private ones as well (all of them, whoever stored them): a business that takes the
    same name later takes the same prefix. One storage's error doesn't keep the other's."""
    try:
        delete_prefix(media_prefix)
    finally:
        delete_prefix(media_prefix, storages["private"])
