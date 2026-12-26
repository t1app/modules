"""The visitors module's prepared page: the account page `/<account_prefix>/` (default
`/account/`, `visitors.account`), added to the site, with no AI call, when the module is
turned on. It shows `<AccountView k="visitors.account" />` (`@takeone/kit/modules/visitors`):
the sign-in form for a visitor who isn't signed in, their profile for one who is. Out of
the menu, the sitemap and search engines (`noindex`).

Its address is the module's `account_prefix` setting, so core reserves it the way it
reserves every module's address (takeone_core.modules.prefixes): no other module's prefix
and no owner page may take it, and a page already there puts the module in conflict
until it is freed.

Its texts come with it (CONTENT), as content.json entries under the page's `module`
value; the owner or the AI edits them like any other text. They are the slots
AccountView and SignInForm read (the kit's src/modules/visitors/slots.ts), the page's title,
and what the page is called (`site.pages.visitors-account.…`)."""

from takeone_core.contracts.declaration import PreparedPages
from takeone_core.themes.project import PageSpec

ACCOUNT = "visitors-account"
CONTENT = {
    f"site.pages.{ACCOUNT}.title": "Your account",
    f"site.pages.{ACCOUNT}.description": "Sign in, and your profile.",
    "visitors.account.title": "Your account",
    # The sign-in form (SignInForm), for every way to sign in.
    "visitors.account.email": "Email",
    "visitors.account.too-many": "Too many tries. Please wait a while and try again.",
    "visitors.account.error": "Something went wrong. Please try again.",
    "visitors.account.done": "You're signed in.",
    # A code by email.
    "visitors.account.use-email-code": "Sign in with a code by email instead",
    "visitors.account.send": "Send me a code",
    "visitors.account.sent": "If that address can receive email, a code is on its way.",
    "visitors.account.code": "6-digit code",
    "visitors.account.verify": "Verify",
    "visitors.account.resend": "Send a new code",
    "visitors.account.other-email": "Use another email",
    "visitors.account.code-invalid": "That code didn't work. Check it or send a new one.",
    # A password.
    "visitors.account.use-password": "Sign in with a password instead",
    "visitors.account.password": "Password",
    "visitors.account.sign-in": "Sign in",
    "visitors.account.password-wrong": "That email and password don't go together.",
    "visitors.account.no-password": "New here, or forgot your password?",
    "visitors.account.new-password": "Choose a password",
    "visitors.account.password-rule": "At least 8 characters, not only numbers.",
    "visitors.account.password-weak": (
        "That password is too easy to guess. Choose a longer or less common one."
    ),
    "visitors.account.set-password": "Save and sign in",
    "visitors.account.have-password": "I have a password",
    # The signed-in visitor's profile (AccountView).
    "visitors.account.signed-in-as": "Signed in as",
    "visitors.account.name": "Your name",
    "visitors.account.language": "The language we write to you in",
    "visitors.account.save": "Save",
    "visitors.account.saved": "Saved.",
    "visitors.account.change-password": "Choose a new password",
    "visitors.account.password-changed": "Your password was changed.",
    "visitors.account.sign-out": "Sign out",
    "visitors.account.delete": "Delete my profile",
    "visitors.account.delete-confirm": "Delete your profile? This can't be undone.",
    "visitors.account.delete-yes": "Yes, delete it",
    "visitors.account.delete-no": "Keep it",
    "visitors.account.deleted": "Your profile was deleted.",
}


def pages(values: dict) -> PreparedPages:
    prefix = values["account_prefix"]
    spec = PageSpec(
        name=ACCOUNT,
        path=f"/{prefix}/",
        in_nav=False,
        noindex=True,
        module="visitors.account",
    )
    return PreparedPages(sources={ACCOUNT: "account"}, pages=[spec], content=dict(CONTENT))
