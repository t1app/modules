from django.db import models


class SignInCode(models.Model):
    """A code emailed to `email`: its keyed hash, never the code. A new code for the same
    email replaces the older unused ones."""

    email = models.EmailField(max_length=254, db_index=True)
    code_hash = models.CharField(max_length=64)
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    used = models.BooleanField(default=False)

    def __str__(self):
        return f"Sign-in code {self.pk}"
