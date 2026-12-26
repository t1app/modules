"""`manage.py admin EMAIL`: somebody who may sign in to /admin, and a link that signs them in now.
The first one is the website's owner, who gets its emails."""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from takeone_server.sign_in import link_for


class Command(BaseCommand):
    help = "Let somebody sign in to /admin, and give the link that signs them in."

    def add_arguments(self, parser):
        parser.add_argument("email", nargs="?")
        parser.add_argument("--remove", action="store_true", help="They can't sign in any more.")
        parser.add_argument("--sign-out", action="store_true", help="Sign them out everywhere.")

    def handle(self, *, email: str | None, remove: bool, sign_out: bool, **options):
        email = (email or input("Your email: ")).strip().lower()
        try:
            validate_email(email)
        except ValidationError:
            raise CommandError(f"{email!r} isn't an email address.") from None
        people = get_user_model().objects
        user = people.filter(username=email).first()
        if remove or sign_out:
            if user is None or not user.is_active:
                raise CommandError(f"{email} can't sign in anyway.")
            user.is_active = not remove
            user.set_unusable_password()  # a new one: what their sessions stand on is gone
            user.save(update_fields=["is_active", "password"])
            self.stdout.write(f"{email} is signed out" + (" for good." if remove else "."))
            return
        if user is None:
            user = people.model(username=email, email=email)
            user.set_unusable_password()
        user.is_active = True
        user.save()
        self.stdout.write(f"{email} may sign in at /admin. This link does it now, once, within")
        self.stdout.write(f"15 minutes:\n\n{link_for(user)}\n")
