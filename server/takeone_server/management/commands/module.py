"""`manage.py module`: the modules of the website, which on take.one are in Settings.

module                          which there are, and what is on
module shop                     its settings
module shop on | off
module shop currency=EUR        change some"""

from django.core.management.base import BaseCommand, CommandError
from takeone_core.capabilities import Actor, CapabilityDenied, registered
from takeone_core.contracts.declaration import Setting, declaration, declarations
from takeone_core.contracts.modules import is_enabled
from takeone_core.contracts.modules import values as values_of
from takeone_core.modules import service
from takeone_core.refusals import Refused


class Command(BaseCommand):
    help = "List the website's modules, switch one on or off, or change its settings."

    def add_arguments(self, parser):
        parser.add_argument("module", nargs="?")
        parser.add_argument("change", nargs="*", help="on, off, or name=value")

    def handle(self, *, module: str | None, change: list[str], **options):
        if module is None:
            for each in declarations():
                state = "on " if is_enabled(each.module) else "off"
                self.stdout.write(f"{state} {each.module}: {each.title}")
            return
        if module not in {each.module for each in declarations()}:
            raise CommandError(f"There is no module {module}.")
        actor = Actor("person", None, None, registered())
        try:
            for word in change:
                self._do(actor, module, word)
        except (Refused, CapabilityDenied, service.SettingRefused) as refused:
            raise CommandError(refused.message) from None
        self._show(module)

    def _do(self, actor: Actor, module: str, word: str) -> None:
        name, equals, value = word.partition("=")
        if word == "on":
            service.enable(actor, module, with_dependencies=True)
        elif word == "off":
            service.disable(actor, module)
        elif equals:
            settings = {s.key: s for s in declaration(module).settings.fields}
            if name not in settings:
                raise CommandError(f"{module} has no setting {name}.")
            if settings[name].kind == "prefix":
                raise CommandError("The pages came with this address, so it stays.")
            service.change(actor, module, {name: _value(settings[name], value)})
        else:
            raise CommandError(f"on, off, or name=value; not {word!r}.")

    def _show(self, module: str) -> None:
        self.stdout.write(f"{module} is {'on' if is_enabled(module) else 'off'}")
        values = values_of(module)
        for setting in declaration(module).settings.fields:
            self.stdout.write(f"  {setting.key}={values[setting.key]}  ({setting.label})")


def _value(setting: Setting, text: str) -> object:
    if setting.kind == "bool":
        if text.lower() not in ("yes", "no", "true", "false"):
            raise CommandError(f"{setting.key} is yes or no.")
        return text.lower() in ("yes", "true")
    if setting.kind == "int":
        try:
            return int(text)
        except ValueError:
            raise CommandError(f"{setting.key} is a whole number.") from None
    return text
