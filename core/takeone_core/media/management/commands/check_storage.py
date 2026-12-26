"""`manage.py check_storage`: write, read and delete a small file in the public and in the private
storage, as the app does. A key that may only read lists a bucket like any other, and what is
broken shows only when an owner sends a file; so a deploy asks this first (deploy/release.sh)."""

import uuid

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management.base import BaseCommand, CommandError

SETTINGS = {"default": "MEDIA_*", "private": "PRIVATE_MEDIA_*"}


def problem(alias: str) -> str | None:
    """What fails first, or None."""
    storage, name, data = storages[alias], f"storage-check/{uuid.uuid4().hex}", b"take.one"
    step = "write"
    try:
        name = storage.save(name, ContentFile(data))
        step = "read"
        with storage.open(name, "rb") as file:
            if file.read() != data:
                return "read: another file came back"
        step = "delete"
        storage.delete(name)
    except Exception as error:  # whatever the storage's library raises
        return f"{step}: {type(error).__name__}: {error}"
    return None


class Command(BaseCommand):
    help = "Check that files can be stored, read and deleted."

    def handle(self, *args, **options):
        failed = False
        for alias, names in SETTINGS.items():
            found = problem(alias)
            failed = failed or found is not None
            self.stdout.write(f"{alias} storage: {found or 'ok'}")
            if found is not None:
                self.stdout.write(f"  Its key ({names} in the env file) needs Object Read & Write.")
        if failed:
            raise CommandError("a storage can't be used")
