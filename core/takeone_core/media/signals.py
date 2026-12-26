"""Stored files follow their rows: a deleted image or rendition takes its file along,
once the deletion is committed (a rolled-back delete keeps it). A storage that fails then is
logged: the row is gone, and the request that deleted it has done what it was asked."""

from django.db import transaction


def delete_file(sender, instance, **kwargs):
    """post_delete of Media and MediaRendition."""
    file = instance.file
    if not file:
        return
    storage, name = file.storage, file.name
    transaction.on_commit(lambda: storage.delete(name), robust=True)
