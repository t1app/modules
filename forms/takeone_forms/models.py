from django.db import models


class Form(models.Model):
    """A form of the website that somebody has answered. What it asks is in the website's texts
    (texts.py); here is only what the owner's list and download need to know of all its answers."""

    prefix = models.CharField(max_length=200, unique=True)  # `contact.quote`
    name = models.CharField(max_length=200)  # for the owner, as it was at the last answer
    questions = models.JSONField(default=list)  # every label it ever had, in their order

    def __str__(self):
        return self.prefix


class Answer(models.Model):
    """What a visitor sent with a form."""

    form = models.ForeignKey(Form, on_delete=models.CASCADE, related_name="answers")
    # [{"label", "text"}] in the form's order: the labels as they were when it was sent.
    parts = models.JSONField()
    # Who, by the kind of name an answer had (answers.py); "" when nothing said.
    name = models.CharField(max_length=200, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=200, blank=True)
    words = models.TextField()  # every text of it, for the search
    page = models.CharField(max_length=200, blank=True)
    # Of its proof of work, which is good once; null without one.
    ticket = models.CharField(max_length=32, null=True, unique=True)  # noqa: DJ001
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    read_at = models.DateTimeField(null=True)  # null: new, nobody opened it yet

    def __str__(self):
        return f"Answer {self.pk}"


class SentFile(models.Model):
    """A file a visitor sent. First it waits for the form that names it by its token; without one
    it goes after an hour. The file itself is in the private storage (contracts.files)."""

    form = models.CharField(max_length=200)  # the prefix of the form it was sent for
    answer = models.ForeignKey(
        Answer, null=True, on_delete=models.CASCADE, related_name="sent_files"
    )
    token_hash = models.CharField(max_length=64, unique=True)
    file_id = models.BigIntegerField(null=True)
    name = models.CharField(max_length=100)
    size = models.BigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return f"File {self.pk}"
