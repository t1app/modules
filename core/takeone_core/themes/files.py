"""How a version's files are kept: as a commit of the website's Git repository
(themes.repository), which the version names (`SiteVersion.commit`). The files are the front end
only: a website's data is never in them, and never versioned.

Nobody outside this package needs to know. A version's files are read with
`SiteVersion.files` and written with `SiteVersion.create_next`.

The commit is made first and the row that names it after, in one transaction under the site's
lock. So a row never names a commit that isn't there, and a commit nobody names is harmless
(`repository.tidy`)."""

import logging
import re

from django.db import connection

from . import repository

logger = logging.getLogger("takeone.themes")


class FilesMissing(Exception):
    """The version is gone, or its commit is."""


def lock_site() -> None:
    """Hold off every other save and clean-up of this website's files until the running
    transaction ends."""
    if not connection.in_atomic_block:
        raise RuntimeError("A version's files are stored and cleaned up in a transaction.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM takeone_themes_sitetheme FOR UPDATE")


NUMBER = re.compile(r"\n*^Version: \d+\s*\Z", re.MULTILINE)  # the end of a message


def message(title: str, description: str, number: int) -> str:
    """A version's commit message: its label, what changed and why, and its number."""
    parts = [" ".join(title.split()) or f"Version {number}", description.strip()]
    return "\n\n".join([*filter(None, parts), f"Version: {number}\n"])


def said(message: str) -> str:
    """What `message` wrote, without the line of the version's number."""
    return NUMBER.sub("", message).strip()


def read(repository_id: str, commit: str) -> dict[str, str]:
    """{path: text} of a version. Raises FilesMissing."""
    try:
        return repository.read(repository_id, commit)
    except (repository.CommitMissing, ValueError) as missing:
        logger.error("themes.commit_missing commit=%s", commit)
        raise FilesMissing(f"The files of {commit or 'the version'} are gone.") from missing
