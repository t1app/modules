from django.db import models


class PrivateFile(models.Model):
    """A file in the website's private storage and the time it is deleted (store.py). The
    row is made before the object is stored and marked `ready` after."""

    area = models.CharField(max_length=40)  # what it is for (store.register_area)
    name = models.CharField(max_length=255)  # its name for people; never in the path
    path = models.CharField(max_length=255, unique=True)  # t/<schema>/<area>/<uuid>
    size = models.BigIntegerField()
    ready = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(db_index=True)

    def __str__(self):
        return f"{self.area} file {self.pk}"
