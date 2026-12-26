"""A business's site (one per schema) and its immutable theme versions."""

from django.db import connection, models, transaction
from django.db.models import Max, Q

from . import files as version_files
from . import repository
from .builds import own_output
from .project import check_project


class InvalidProject(ValueError):
    """The files failed check_project; `errors` lists why (fed back to the model)."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _schema() -> str | None:
    """The schema queries run in; None in single mode."""
    return getattr(connection, "schema_name", None)


def _pictures_named(files: dict[str, str]) -> list[str]:
    """The keys of the pictures these files name, for the version's row: the images' clean-up asks
    it, and is told now, also for a version that is pruned before it runs. The site's lock is
    held."""
    from takeone_core.media.library import note_named  # it reads the versions

    return sorted(note_named(files.values()))


class SiteTheme(models.Model):
    """The business's site. Exactly one row per schema.

    Its pk is the tenant's pk (set on creation), so `site.id` is unique across
    businesses and `Cache-Tag: site-<id>` purges only this business.
    """

    singleton = models.BooleanField(default=True, editable=False)
    published_version = models.ForeignKey(
        "SiteVersion", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    default_language = models.CharField(max_length=10, default="en")
    # The website's Git repository (themes.repository), made at its first version.
    repository = models.CharField(max_length=32, default=repository.new_id, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(singleton=True), name="site_theme_singleton_true"),
            models.UniqueConstraint(fields=["singleton"], name="site_theme_one_row"),
        ]

    def __str__(self):
        return f"Site {self.pk}"

    @classmethod
    def current(cls) -> "SiteTheme":
        """The site of the current business (the current schema)."""
        return cls.objects.get()


class SiteVersion(models.Model):
    """One set of site files, which never changes. Numbers increase per site.

    A version is there at once. Only a deploy builds one, and gives it the output that visitors
    get, at `published_prefix` (`take_output`; takeone_core.themes.builds).

    `files` reads its files and keeps them on this object; a version loaded from the
    database, alone or in a list, holds none until then. `create_next` writes them.
    """

    site = models.ForeignKey(SiteTheme, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children"
    )
    commit = models.CharField(max_length=40, default="", editable=False)  # its files (themes.files)
    named = models.JSONField(default=list, editable=False)  # the media keys its files name
    label = models.CharField(max_length=200)  # "Generated from brief", "Edit: hero"
    created_by_action = models.CharField(max_length=100)
    pinned = models.BooleanField(default=False)  # kept by prune_versions
    created_at = models.DateTimeField(auto_now_add=True)
    # Its output ("": it was never deployed), and the site runtime that made it.
    published_prefix = models.CharField(max_length=255, blank=True)
    build_runtime = models.CharField(max_length=100, blank=True)
    # {its output: {media key: page names}}, filled when first asked for (themes.pictures).
    pictures = models.JSONField(null=True, editable=False)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["site", "number"], name="site_version_number_unique")
        ]

    def __str__(self):
        return f"v{self.number} {self.label}"

    @classmethod
    def from_db(cls, db, field_names, values):
        version = super().from_db(db, field_names, values)
        version._schema = _schema()
        return version

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self.__dict__.pop("_files", None)

    @property
    def files(self) -> dict[str, str]:
        """{path: text}, read at the first use. Raises FilesMissing when the version is
        gone by then, and RuntimeError outside its website's schema, where its id is
        another website's version."""
        if "_files" not in self.__dict__:
            if self.__dict__.get("_schema", _schema()) != _schema():
                raise RuntimeError("A version's files are read inside its own website.")
            self._files = version_files.read(self.site.repository, self.commit)
        return self._files

    def history(self) -> bytes:
        """The version with all it came from, as a Git bundle."""
        return repository.history(self.site.repository, self.number)

    def message(self) -> str:
        """What it changed, and why: its commit's message, without the line of its number."""
        return version_files.said(repository.message(self.site.repository, self.commit))

    def _commit(
        self,
        site: SiteTheme,
        files: dict[str, str],
        before: "SiteVersion | None",
        said: str,
    ) -> None:
        """Make `files` this version's commit with the message `said`, on that of the version it
        came from. The site's lock is held, and the caller saves the row."""
        parent = before.commit if before is not None else ""
        self.commit = repository.commit(site.repository, self.number, files, said, parent)
        self.named = _pictures_named(files)

    @classmethod
    def create_next(
        cls,
        site: SiteTheme,
        files: dict[str, str],
        *,
        label: str,
        created_by_action: str,
        parent: "SiteVersion | None" = None,
        pinned: bool = False,
        description: str = "",
    ) -> "SiteVersion":
        """Store `files` as the site's next version. `description`: what changed and why, for
        its commit's message, after the label. Raises InvalidProject (nothing stored) unless
        the files pass check_project.

        Concurrent callers are serialized by a row lock on the site, so numbers
        never collide and the repository's clean-up (themes.jobs) waits.
        """
        errors = check_project(files)
        if errors:
            raise InvalidProject(errors)
        with transaction.atomic():
            SiteTheme.objects.select_for_update().get(pk=site.pk)
            last = cls.objects.filter(site=site).aggregate(n=Max("number"))["n"] or 0
            version = cls(
                site=site,
                number=last + 1,
                parent=parent,
                label=label,
                created_by_action=created_by_action,
                pinned=pinned,
            )
            said = version_files.message(label, description, version.number)
            version._commit(site, files, cls.latest(site), said)
            version.save(force_insert=True)
        version._schema, version._files = _schema(), dict(files)
        return version

    def take_output(self, prefix: str, runtime: str) -> None:
        """Its build's output, made with `runtime`, is stored at `prefix`. ValueError unless
        that is an output of this business (prune deletes what a version points at)."""
        if not own_output(prefix):
            raise ValueError(f"Not this business's build output: {prefix!r}.")
        self.published_prefix, self.build_runtime = prefix, runtime
        self.save(update_fields=["published_prefix", "build_runtime"])

    @classmethod
    def latest(cls, site: SiteTheme) -> "SiteVersion | None":
        """The site's newest version: what the preview shows, what every change starts from and
        what Deploy publishes."""
        return cls.objects.filter(site=site).order_by("-number").first()


def create_site_theme(sender, tenant, **kwargs) -> None:
    """tenant_schema_ready receiver (runs in the tenant's schema); idempotent."""
    SiteTheme.objects.get_or_create(pk=tenant.pk)


def note_repository(sender, tenant, **kwargs) -> None:
    """tenant_deleting receiver: which repository is the website's, before its schema goes."""
    tenant.site_repositories = list(SiteTheme.objects.values_list("repository", flat=True))


def delete_repository(sender, tenant, **kwargs) -> None:
    """tenant_deleted receiver: the website is gone, so is its repository."""
    for left in getattr(tenant, "site_repositories", ()):
        repository.delete(left)
