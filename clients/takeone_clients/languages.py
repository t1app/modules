"""The languages of the website's clients, for the setting `languages`: the list to tick of
which languages the emails are written in.

The names are the same as the visitors module's (takeone_visitors/languages.py), copied, since
a module never imports another. A tag that isn't here is shown as it is."""

from django.db.models import CharField, Count, Subquery, Value
from django.db.models.functions import Coalesce
from takeone_core.themes.models import SiteTheme

from .models import Client

NAMES: dict[str, str] = {
    "ar": "Arabic",
    "bg": "Bulgarian",
    "bs": "Bosnian",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "es": "Spanish",
    "et": "Estonian",
    "fi": "Finnish",
    "fr": "French",
    "ga": "Irish",
    "hr": "Croatian",
    "hu": "Hungarian",
    "it": "Italian",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "mk": "Macedonian",
    "mt": "Maltese",
    "nl": "Dutch",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "sq": "Albanian",
    "sr": "Serbian",
    "sv": "Swedish",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "zh": "Chinese",
}


def name(tag: str) -> str:
    return NAMES.get(tag, tag)


def clients_languages() -> list[tuple[str, str, int]]:
    """(tag, name, how many clients) of every language the clients have but the website's own
    (always written), the most spoken first. One query: it runs whenever the settings are
    shown, and in the AI's tools."""
    # The website's one SiteTheme row; "" without one, so that no language is left out.
    website = Coalesce(
        Subquery(SiteTheme.objects.values("default_language")[:1]),
        Value(""),
        output_field=CharField(),
    )
    counted = (
        Client.objects.exclude(language="")
        .alias(website=website)
        .exclude(language=website)
        .values("language")
        .annotate(n=Count("pk"))
        .values_list("language", "n")
    )
    found = [(tag, name(tag), n) for tag, n in counted]
    return sorted(found, key=lambda each: (-each[2], each[1]))
