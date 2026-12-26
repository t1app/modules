"""`manage.py pages`: after a change in pages/, visitors see them as they are now."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from takeone_server import setup


class Command(BaseCommand):
    help = "Show the pages as they are now in pages/."

    def handle(self, **options):
        if setup.website() is None:
            raise CommandError("There is no website here yet: run `python manage.py setup`.")
        try:
            count = setup.show_pages(settings.BASE_DIR)
        except setup.CantRead as error:
            raise CommandError(str(error)) from None
        self.stdout.write(f"{count} pages are live.")
