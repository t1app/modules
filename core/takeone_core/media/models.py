"""A business's images and their resized copies (renditions), in its own schema.

Originals are stored cleaned (images.cleaned_file: metadata stripped, HEIC/AVIF
converted) under `t/<schema>/original_images/`; renditions are made from them with
Willow (renditions.py) under `t/<schema>/images/` and recorded as MediaRendition rows,
so each (image, spec) is resized once. RenditionSource and Rendition hold what any store of
images shares (the platform's stock photos are another one).
"""

import hashlib
import secrets
import string

from django.core.files.base import ContentFile
from django.db import IntegrityError, models, transaction

from . import limits
from .storage import media_prefix

_KEY_ALPHABET = string.ascii_letters + string.digits


def new_media_key() -> str:
    """`m/<16 random letters and digits>`: the handle sites and the builder use for a photo."""
    return "m/" + "".join(secrets.choice(_KEY_ALPHABET) for _ in range(16))


RENDER_TRIES = 3  # create_rendition's makes while the image is adjusted under it


class SourceImageIOError(OSError):
    """The original file can't be read from storage (deleted, or storage down)."""


def _original_upload_to(instance, filename: str) -> str:
    return f"{media_prefix()}original_images/{filename}"


def _rendition_upload_to(instance, filename: str) -> str:
    return f"{media_prefix()}images/{filename}"


class RenditionSource(models.Model):
    """A stored original and its resized copies. A subclass has `file` (an ImageField), a
    `stem` (what its files are called) and `renditions`, the reverse of the foreign key of its
    own Rendition model. images.fill sets these fields from an upload."""

    width = models.PositiveIntegerField(editable=False)
    height = models.PositiveIntegerField(editable=False)
    mime = models.CharField(max_length=50, editable=False)
    file_size = models.PositiveIntegerField(null=True, editable=False)
    file_hash = models.CharField(max_length=40, blank=True, editable=False)
    # The point the sites crop the image around (CSS `object-position`), as fractions of the
    # width and height (0.1 to 0.9): found at ingest (images.focal_point), moved by the AI
    # (images.adjust). None: the centre.
    focal_x = models.FloatField(null=True, blank=True, editable=False)
    focal_y = models.FloatField(null=True, blank=True, editable=False)

    class Meta:
        abstract = True

    @property
    def stem(self) -> str:
        raise NotImplementedError

    def get_rendition(self, spec: str) -> "Rendition":
        """The rendition for `spec` (renditions.parse_spec), made on first use.
        Raises InvalidSpec, or SourceImageIOError when the original can't be read."""
        from .renditions import parse_spec

        spec = parse_spec(spec).spec
        cached = self._renditions_cache().get(spec)
        if cached is not None:
            return cached
        rendition = self.renditions.filter(spec=spec).first() or self.create_rendition(spec)
        self._renditions_cache()[spec] = rendition
        return rendition

    def get_renditions(self, *specs: str) -> dict[str, "Rendition"]:
        return {spec: self.get_rendition(spec) for spec in specs}

    def create_rendition(self, spec: str) -> "Rendition":
        """Resize the original for `spec` and store it (a concurrent maker's row wins).

        A rendition is saved only while the original it was made from is still the row's
        (checked under the row's lock, which images.adjust holds while it changes it): else
        it is discarded and made again, so none made from an earlier original outlives a
        rotate."""
        from .renditions import render

        for _ in range(RENDER_TRIES):
            source = self.file.name
            try:
                with self.file.storage.open(self.file.name, "rb") as f:
                    original = f.read()
            except Exception as e:  # missing file, or the storage refused (S3 has its own errors)
                raise SourceImageIOError(f"can't read {self.file.name}") from e
            content, width, height, ext = render(original, spec)
            made_from = self.renditions.field.name  # the foreign key back to this image
            rendition = self.renditions.model(
                **{made_from: self}, spec=spec, width=width, height=height
            )
            # A random part: two first renders at once never write to the same name (S3's
            # file_overwrite=False is check-then-upload, so both could pick one name).
            token = secrets.token_hex(4)
            name = f"{self.stem}.{spec.replace('|', '.')}.{token}.{ext}"
            rendition.file.save(name, ContentFile(content), save=False)
            try:
                with transaction.atomic():
                    current = (
                        type(self)
                        .objects.select_for_update()
                        .filter(pk=self.pk)
                        .values_list("file", flat=True)
                        .first()
                    )
                    if current != source:
                        rendition.file.storage.delete(rendition.file.name)
                        if current is None:
                            raise SourceImageIOError(f"{source} was deleted")
                        self.refresh_from_db()
                        self._renditions_cache().clear()
                        continue
                    rendition.save()
            except IntegrityError:
                winner = self.renditions.get(spec=spec)
                if winner.file.name != rendition.file.name:  # never the file the row points at
                    rendition.file.storage.delete(rendition.file.name)
                return winner
            return rendition
        raise SourceImageIOError(f"{self.file.name} kept changing")

    @property
    def focal(self) -> list[float] | None:
        """The focal point as the sites get it ([across, down]), or None for the centre."""
        if self.focal_x is None or self.focal_y is None:
            return None
        return [self.focal_x, self.focal_y]

    @property
    def version(self) -> str:
        """A short name for the original's contents: in image URLs (`?v=`), so a rotated
        image has new URLs and a long-cached old one is never shown."""
        return self.file_hash[:10]

    def drop_renditions(self) -> None:
        """Delete the renditions' rows (the files go with them once this commits,
        media.signals): the next request makes them again, under new file names."""
        self.renditions.all().delete()
        self._renditions_cache().clear()

    def _renditions_cache(self) -> dict:
        cache = self.__dict__.get("_tk_renditions")
        if cache is None:
            cache = self.__dict__["_tk_renditions"] = {}
        return cache


class Rendition(models.Model):
    """A resized copy of an image for one spec, e.g. "max-2400x2400|format-webp". A subclass
    has the foreign key to its RenditionSource (unique with `spec`) and `file`."""

    spec = models.CharField(max_length=255)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True

    @property
    def url(self) -> str:
        return self.file.url


class Media(RenditionSource):
    """An uploaded image. `key` is its handle in themes and in the AI's answers."""

    key = models.CharField(max_length=18, unique=True, default=new_media_key, editable=False)
    title = models.CharField(max_length=255)
    alt = models.CharField(max_length=255, blank=True)
    # Long enough for the `t/<schema>/original_images/` prefix on long slugs.
    file = models.ImageField(upload_to=_original_upload_to, max_length=255)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    # Whose rules and allowance the image counts against: `general` or a pool registered with
    # limits.register_pool (checked when a new image, or a new pool, is saved).
    pool = models.CharField(
        max_length=limits.NAME_MAX,
        default=limits.GENERAL,
        db_default=limits.GENERAL,
        db_index=True,
    )
    # Of a library picture (`general`): since when no version of the website names it, or since
    # another picture took its place (library.replace_picture).
    unused_since = models.DateTimeField(null=True, editable=False)
    # Of a library picture: known never to have been named by a version, so it goes ADDED_KEPT
    # after it was added (library.clean_up). False when that isn't known, as for every picture
    # of the releases before this column: then it has the longer time, from its mark on.
    never_named = models.BooleanField(default=False, db_default=False, editable=False)
    # Of a library picture that another one replaced: the `stem` of the row it hung in. The two
    # rows trade files, so this one has the former picture (library.replace_picture).
    former_of = models.CharField(
        max_length=16, blank=True, default="", db_default="", editable=False
    )

    class Meta:
        verbose_name = "media"
        verbose_name_plural = "media"

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        """A new image is checked against the upload limits under the business's
        upload lock, held until the row is committed (raises limits.UploadLimited). A new
        image, or a change of pool, to one nobody registered is a ValueError, before any file
        is written; an image already in the pool of a module no longer installed stays
        changeable.

        A raw file (one that didn't come through images.ingest, so `mime` is empty) is
        cleaned first, outside the lock (decoding is slow; the business's other uploads
        shouldn't wait for it); if the limits then refuse the image, the cleaned file it
        wrote is deleted.
        """
        pool = self.__dict__.get("pool")
        if self._state.adding or pool != getattr(self, "_stored_pool", None):
            limits.rule_of(self.pool)
        written = None
        if self.file and not self.mime:
            self._clean_file()
            written = self.file.name
        if not self._state.adding:
            super().save(*args, **kwargs)
            return
        self.never_named = self.pool == limits.GENERAL
        try:
            with transaction.atomic():
                limits.lock()
                limits.check_upload(self.file_size or 0, self.pool)
                super().save(*args, **kwargs)
        except limits.UploadLimited:
            if written:
                self.file.storage.delete(written)
            raise

    @property
    def stem(self) -> str:
        return self.key[2:]

    @classmethod
    def from_db(cls, db, field_names, values):
        media = super().from_db(db, field_names, values)
        media._stored_pool = media.__dict__.get("pool")  # None when it wasn't loaded
        return media

    def _clean_file(self) -> None:
        """Clean a file that reached the model without ingest(): re-encoded like every
        other upload. Raises MediaRejected."""
        from .images import cleaned_file

        old_name = self.file.name if getattr(self.file, "_committed", False) else None
        cleaned, self.mime, focal = cleaned_file(self.file, self.key[2:])
        content = cleaned.read()
        cleaned.seek(0)
        self.file.save(cleaned.name, cleaned, save=False)
        if old_name and old_name != self.file.name:
            self.file.storage.delete(old_name)
        self.width, self.height = cleaned.width, cleaned.height
        self.focal_x, self.focal_y = focal or (None, None)
        self.file_size = len(content)
        self.file_hash = hashlib.sha1(content).hexdigest()


class MediaRendition(Rendition):
    media = models.ForeignKey(Media, related_name="renditions", on_delete=models.CASCADE)
    file = models.ImageField(upload_to=_rendition_upload_to, max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("media", "spec"), name="unique_media_rendition")
        ]

    def __str__(self):
        return f"{self.media.key} {self.spec}"
