"""`manage.py setup`: everything a new server needs, and nothing a second time."""

import sys

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from takeone_server import setup


class Command(BaseCommand):
    help = "Make the tables, read the website that was downloaded, and ask for its first admin."

    def add_arguments(self, parser):
        parser.add_argument("--no-input", action="store_true", help="Ask for nothing.")

    def handle(self, *, no_input: bool, **options):
        call_command("migrate", interactive=False, verbosity=0)
        call_command("collectstatic", interactive=False, verbosity=0)
        self.stdout.write("The tables are ready.")
        tenant = setup.website()
        if tenant is None:
            try:
                made = setup.make(settings.BASE_DIR)
            except setup.CantRead as error:
                raise CommandError(str(error)) from None
            tenant = made.website
            self.stdout.write(
                f"{tenant.display_name} is here: {made.pages} pages, {made.files} photos and "
                f"{made.rows} rows of data."
            )
        else:
            self.stdout.write(f"{tenant.display_name} was here already.")
        setup.at_its_domain(tenant)
        if not get_user_model().objects.exists():
            if no_input or not sys.stdin.isatty():
                self.stdout.write("Nobody can sign in yet: run `python manage.py admin EMAIL`.")
            else:
                call_command("admin")
        scheme = "https" if settings.WEBSITE_HTTPS else "http"
        self.stdout.write(f"Its address is {scheme}://{settings.WEBSITE_DOMAIN}, and /admin there.")
