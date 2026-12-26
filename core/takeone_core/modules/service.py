"""Each website's modules (D3): the switch, dependencies, declared settings and deleting
a module's data. Every function runs in the current website's schema. Switching and
deleting are the owner's (`modules.manage`, `modules.delete_data`); each setting needs
its declared capability. What modules use of it (`is_enabled`, `require_enabled`, `values`,
`ModuleOff` and the signals sent here) is takeone_core.contracts.modules."""

from functools import partial

from django.apps import apps
from django.db import transaction
from django.dispatch import Signal
from django.utils import timezone

from takeone_core import plans
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.declaration import ModuleDeclaration, Setting, declaration, declarations
from takeone_core.contracts.modules import (
    ModuleOff,
    module_switched,
    prefix_changed,
    settings_changed,
)
from takeone_core.contracts.platform import SITE_CHANGE_ACTION
from takeone_core.tenancy import sweeps
from takeone_core.tenancy.context import current_tenant
from takeone_core.themes.models import SiteTheme, SiteVersion

from . import exports, prefixes, states
from .models import KeptAnswer, ModuleState, lock_website_modules

MANAGE = "modules.manage"
DELETE_DATA = "modules.delete_data"

NEEDS = "Turn on {names} first, or turn them on together."
NEEDED_BY = "{names} need this module. Turn them off first."
ALWAYS_ON = "{title} is always on."
DELETE_WHILE_ON = "Turn this module off before deleting its data."
CONFIRM = "Type {module} to confirm."
UNKNOWN_SETTING = "There's no setting called {key}."
# A setting's refusal is "<its label>: <message>".
NOT_ON_OFF = "Choose on or off."
NOT_A_NUMBER = "Enter a whole number."
TOO_SMALL = "Use at least {min}."
TOO_LARGE = "Use at most {max}."
NOT_A_CHOICE = "Choose one of the options."
NOT_TEXT = "Enter text."
TOO_LONG = "Use at most {max} characters."
NOT_PICKS = "Tick only what the list offers, each once."


class SettingRefused(Exception):
    """A module rule said no; `message` is safe to show."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def save_site_change(files: dict[str, str], label: str, actor: Actor | None, context=None) -> int:
    """The self-host default for `takeone_core.contracts.platform.change_site`: `files`
    saved as the site's next version, with no AI turn check
    (`context` unused). Raises InvalidProject."""
    site = SiteTheme.current()
    version = SiteVersion.create_next(
        site,
        files,
        label=label,
        created_by_action=SITE_CHANGE_ACTION,
        parent=SiteVersion.latest(site),
    )
    return version.number


def _send_on_commit(signal: Signal, **kwargs) -> None:
    transaction.on_commit(partial(signal.send, sender=ModuleState, **kwargs))


def _state(module: str) -> ModuleState | None:
    """Read once per request (states): to change one, get it from the database."""
    return states.of_website().get(module)


def _merged(decl: ModuleDeclaration, state: ModuleState | None) -> dict:
    stored = state.values if state else {}
    return {s.key: stored.get(s.key, s.default) for s in decl.settings.fields}


def _names(modules: list[str]) -> str:
    titles = [declaration(m).title for m in modules]
    return titles[0] if len(titles) == 1 else ", ".join(titles[:-1]) + " and " + titles[-1]


def _enabled(module: str) -> bool:
    """The read behind takeone_core.contracts.modules.is_enabled."""
    if declaration(module).always_on:
        return True
    state = _state(module)
    return state is not None and state.enabled


def _values(module: str) -> dict:
    """The read behind takeone_core.contracts.modules.values."""
    return _merged(declaration(module), _state(module))


def _dependency_order(module: str) -> list[str]:
    """`module` and everything it depends on, each after its own dependencies."""
    order: list[str] = []

    def visit(name: str, path: tuple[str, ...]) -> None:
        if name in path:
            raise ValueError(f"modules depend on each other: {' -> '.join((*path, name))}")
        if name in order:
            return
        for dependency in declaration(name).depends_on:
            visit(dependency, (*path, name))
        order.append(name)

    visit(module, ())
    return order


def enable(actor: Actor, module: str, *, with_dependencies: bool = False) -> list[str]:
    """Turn `module` on (and its missing dependencies, with the flag); the modules it
    turned on. Stores each one's defaults and records its prefix conflicts."""
    require(actor, MANAGE)
    with transaction.atomic():
        lock_website_modules()
        off = [m for m in _dependency_order(module) if not _enabled(m)]
        needed = [m for m in off if m != module]
        if needed and not with_dependencies:
            raise SettingRefused(NEEDS.format(names=_names(needed)))
        for name in off:
            state, _ = ModuleState.objects.get_or_create(module=name)
            state.values = _merged(declaration(name), state)
            state.conflicts = prefixes.find_conflicts(name, state.values)
            state.enabled = True
            state.enabled_at = timezone.now()
            state.save()
            _send_on_commit(module_switched, module=name, enabled=True)
        for name in off:
            sweeps.after_enable(name)
    return off


def disable(actor: Actor, module: str) -> None:
    """Turn `module` off, keeping its data and settings. Modules in conflict with its
    prefixes are rechecked."""
    require(actor, MANAGE)
    decl = declaration(module)
    if decl.always_on:
        raise SettingRefused(ALWAYS_ON.format(title=decl.title))
    with transaction.atomic():
        lock_website_modules()
        dependents = [d.module for d in declarations() if module in d.depends_on]
        dependents = [m for m in dependents if _enabled(m)]
        if dependents:
            raise SettingRefused(NEEDED_BY.format(names=_names(dependents)))
        state = ModuleState.objects.filter(module=module, enabled=True).first()
        if state is None:
            return
        if decl.refuse_off is not None and (why := decl.refuse_off()):
            raise SettingRefused(why)
        state.enabled = False
        state.save()
        _send_on_commit(module_switched, module=module, enabled=False)
    prefixes.recheck_conflicts()


def has_data(module: str) -> bool:
    """Whether delete_module_data would delete something an owner knows of: a row in one of the
    module's own tables, but those it `keeps`, or a setting they changed."""
    decl = declaration(module)
    state = _state(module)
    if _merged(decl, state) != _merged(decl, None):
        return True
    if decl.data.delete is None:
        return False
    app = apps.get_containing_app_config(decl.data.delete.__module__)
    if app is None or app.name.startswith("takeone_core"):
        return True  # its tables aren't known: never say that there is nothing
    models = (m for m in app.get_models() if m.__name__ not in decl.data.keeps)
    return any(model._default_manager.exists() for model in models)


def delete_module_data(actor: Actor, module: str, *, confirm: str) -> None:
    """Delete everything `module` stored on this website (but what its declaration says it
    keeps), its settings, its prepared exports and the kept answers of its content API
    included. Only while it is off, and
    `confirm` must be the module's name."""
    require(actor, DELETE_DATA)
    decl = declaration(module)
    if decl.always_on:
        raise SettingRefused(ALWAYS_ON.format(title=decl.title))
    with transaction.atomic():
        lock_website_modules()
        if _enabled(module):
            raise SettingRefused(DELETE_WHILE_ON)
        if confirm != module:
            raise SettingRefused(CONFIRM.format(module=module))
        if decl.data.delete is not None:
            decl.data.delete()
        exports.delete_exports(module)
        KeptAnswer.objects.filter(module=module).delete()
        ModuleState.objects.filter(module=module).delete()
    prefixes.recheck_conflicts()


def _kind_refusal(setting: Setting, value) -> str | None:
    match setting.kind:
        case "bool":
            return None if isinstance(value, bool) else NOT_ON_OFF
        case "int":
            if type(value) is not int:
                return NOT_A_NUMBER
            if setting.min is not None and value < setting.min:
                return TOO_SMALL.format(min=setting.min)
            if setting.max is not None and value > setting.max:
                return TOO_LARGE.format(max=setting.max)
            return None
        case "choice":
            return None if value in [choice for choice, _ in setting.choices] else NOT_A_CHOICE
        case "text":
            if not isinstance(value, str):
                return NOT_TEXT
            if len(value) > setting.max_length:
                return TOO_LONG.format(max=setting.max_length)
            return None
        case "picks":
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                return NOT_PICKS
            offered = {offer for offer, _label, _count in _picks(setting)}
            return None if len(set(value)) == len(value) and set(value) <= offered else NOT_PICKS
        case _:  # prefix: checked when it changes (prefixes.check_prefix)
            return None


def _picks(setting: Setting) -> list[tuple[str, str, int]]:
    """A list to tick's choices as they stand now; none for any other kind."""
    return list(setting.picks()) if setting.kind == "picks" and setting.picks else []


def change(actor: Actor, module: str, changes: dict) -> list[str]:
    """Change some of `module`'s settings; the keys whose value changed, in declared
    order. All or nothing: any refusal changes nothing."""
    decl = declaration(module)
    by_key = {s.key: s for s in decl.settings.fields}
    with transaction.atomic():
        lock_website_modules()
        if not _enabled(module):
            raise ModuleOff()
        for key in changes:
            if key not in by_key:
                raise SettingRefused(UNKNOWN_SETTING.format(key=key))
        for key, value in changes.items():
            if refusal := _kind_refusal(by_key[key], value):
                raise SettingRefused(f"{by_key[key].label}: {refusal}")
        state, _ = ModuleState.objects.get_or_create(module=module)
        old = _merged(decl, state)
        changed = [
            s for s in decl.settings.fields if s.key in changes and changes[s.key] != old[s.key]
        ]
        for setting in changed:
            require(actor, setting.capability)
        new = {**old, **{s.key: changes[s.key] for s in changed}}
        for setting in changed:
            if setting.kind == "prefix":
                refusal = prefixes.check_prefix(module, setting.key, new[setting.key], new)
                if refusal:
                    raise SettingRefused(f"{setting.label}: {refusal}")
        if decl.settings.validate is not None and (refusal := decl.settings.validate(old, new)):
            raise SettingRefused(refusal)
        if not changed:
            return []
        state.values = new
        state.save()
        _send_on_commit(settings_changed, module=module, keys=[s.key for s in changed])
        moved = [s.key for s in changed if s.kind == "prefix"]
        for key in moved:
            _send_on_commit(prefix_changed, module=module, key=key, old=old[key], new=new[key])
    if moved:
        prefixes.recheck_conflicts()
    return [s.key for s in changed]


def describe(module: str) -> dict:
    """The module's catalogue entry, switch and settings, as the dashboard and the AI
    read them."""
    decl = declaration(module)
    state = _state(module)
    current = _merged(decl, state)
    enabled = decl.always_on or bool(state and state.enabled)
    conflicts = state.conflicts if enabled and state else {}
    tenant = current_tenant()

    def conflict(setting: Setting) -> dict | None:
        clash = conflicts.get(setting.key)
        if clash is None:
            return None
        return {
            "path": clash["path"],
            "title": clash["title"],
            "message": prefixes.conflict_message(clash),
        }

    return {
        "module": decl.module,
        "title": decl.title,
        "description": decl.description,
        "adds": list(decl.adds),
        "price": decl.price,
        "depends_on": list(decl.depends_on),
        "enabled": enabled,
        "always_on": decl.always_on,
        "settings": [
            {
                "key": s.key,
                "kind": s.kind,
                "label": s.label,
                "help": s.help,
                "default": s.default,
                "value": current[s.key],
                "choices": [{"value": value, "label": label} for value, label in s.choices],
                "picks": [
                    {"value": value, "label": label, "count": count}
                    for value, label, count in _picks(s)
                ],
                "min": s.min,
                "max": s.max,
                "conflict": conflict(s),
            }
            for s in decl.settings.fields
        ],
        "limits": [
            {
                "key": limit.key,
                "label": limit.label,
                "unit": limit.unit,
                "value": plans.limit(tenant, limit.key, limit.default),
            }
            for limit in decl.settings.limits
        ],
    }
