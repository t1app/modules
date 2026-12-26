"""The clients module's refusals (takeone_core.refusals): every door answers them the same way.
Messages never echo what was sent."""

from takeone_core.refusals import Refused as CoreRefused

CLIENT_MISSING = "There's no such client."
NOT_VALID = "This client can't be saved as it is."
EMAIL_WRONG = "Write one email address, like ana@example.com."
EMAIL_TAKEN = "There's a client with this email address already."
EMAIL_FIXED = "A client's email address can't be changed. Add a new client for the new address."
NAME_WRONG = "Write a name on one line, of at most {max} characters."
LANGUAGE_WRONG = "That isn't a language."
EMAILS_WRONG = "Choose what this client said of emails."
STOPPED = (
    "This client stopped your emails. Only they can say yes again, themselves; you can't change "
    "it for them."
)
SUPPRESSED = (
    "This address stopped your emails before, so the client is added as stopped: only they can "
    "say yes again."
)
TAGS_WRONG = "Use at most {max} tags, each on one line of at most {length} characters."
NOTES_WRONG = "Write at most {max} characters of notes."
UNKNOWN_FIELD = "This client has no such field."
FIELD_WRONG = {
    "text": "Write one line of at most {max} characters.",
    "number": "Write a whole number.",
    "date": "Write a date, like 2026-04-02.",
    "bool": "Choose yes or no.",
    "choice": "Choose one of the field's choices.",
}
# A sheet's date left out, the client saved: "<key>: left out: <why>".
LEFT_OUT = "left out:"
DATE_UNCLEAR = (
    "it reads day first and month first alike; the sheet's order (dates) or a date written as "
    "2026-04-02 says which."
)
DATE_NOT_IN_ORDER = "it doesn't read {order}, as the sheet's dates are said to."
DATE_ZONED = "a time with a time zone, whose day depends on where it is read."
FIELD_THERE = "There's a field with this key already: fill it, it isn't added again."
NOTE_WRONG = "Write a note of at most {max} characters."
TOO_MANY_CLIENTS = "At most {max} clients a call: save the rest in the next one."
TOO_MANY_IN_CHAT = (
    "At most {max} clients named in the chat a call: a longer list is a sheet, for the importer."
)
IMPORTED_WRONG = "Client {n} (item {n}): {why}"
FIELDS_INVALID = "These fields can't be saved as they are. Each wrong place is named."
FIELD_KEY_WRONG = (
    "Write a key of lower-case letters, digits and _, starting with a letter, at most 40 "
    "characters, and not one of a client's own (email, name, tags…)."
)
FIELD_LABEL_WRONG = "Write a label on one line, of at most {max} characters."
FIELD_LABEL_TAKEN = (
    "Another field, or a placeholder of the emails ({first name}, {service}…), has this label "
    "already: choose another."
)
FIELD_KIND_WRONG = "Choose one of: text, number, date, bool, choice."
FIELD_KIND_FIXED = "A field's kind can't change: add a new field for the new kind."
FIELD_CHOICES_WRONG = (
    "A choice field needs 1 to {max} different choices, each on one line of at most {length} "
    "characters."
)
FIELD_NO_CHOICES = "Only a choice field has choices."
TOO_MANY_FIELDS = "Your clients can have at most {max} fields."
FOOTER_LANGUAGE = "Each footer is named by its language, like en or bg."
FOOTER_WRONG = "Write the footer on one line, of at most {max} characters."
FOOTER_PLACEHOLDER = "A footer may hold only the placeholder {name}, the business's name."
SERVICE_WRONG = "Write the service on one line, of at most {max} characters."


class Refused(CoreRefused):
    pass


class ClientMissing(Refused):
    def __init__(self):
        super().__init__("not_found", CLIENT_MISSING)


NO_APP = "No marketing app is connected: your rules send the follow-ups."
