from django.db import models


class VisitorPassword(models.Model):
    """A visitor's password: Django's salted, slow hash of it, never the password. The database
    deletes it with the visitor by itself (migration 0002): a release that doesn't know this table
    yet, or again after a rollback, can still delete a visitor."""

    visitor = models.OneToOneField(
        "takeone_visitors.Visitor",
        on_delete=models.CASCADE,
        related_name="password",
        db_constraint=False,  # the migration makes it, with ON DELETE CASCADE
    )
    hash = models.CharField(max_length=256)
    changed = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Password of visitor {self.visitor_id}"
