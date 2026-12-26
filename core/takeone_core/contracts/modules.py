"""What a module asks of the module registry: whether it is on (`is_enabled`, or
`require_enabled`, which its services call: core asks at the visitors' door and for the
content), its settings (`values`), and
the signals core sends: when a module is switched, when its settings change, and when an
image of the website's media library is adjusted. And a module's regular work inside every
website: the sweeps it declares (`Sweep`), and a visit at a time of its own (`visit_me`).

The registry's machinery (switching, saving settings, deleting a module's data) is
`takeone_core.modules.service`; it sends these signals. Reading a module's state is that
machinery's too, and visits are `takeone_core.tenancy.visits`', so the functions here import
them inside."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args

from django.dispatch import Signal

MODULE_OFF = "This module is off on this website. Turn it on in Settings, under Modules."

# Sent on commit (keywords `module`, `enabled`) after a module is switched; the shop purges on
# it.
module_switched = Signal()
# Sent on commit (keywords `module`, `key`, `old`, `new`) after a prefix changes; Part 5
# moves the module's pages on it.
prefix_changed = Signal()
# Sent on commit (keywords `module`, `keys`: the changed settings, in declared order)
# after a module's settings are saved; the shop purges its public answers on it.
settings_changed = Signal()
# Sent on commit (keyword `key`, the image's media key) after an image of this website is
# turned or its focal point moved (takeone_core.media.images.adjust); a module whose cached
# public answers show images (their size, version or focal point) purges them on it.
media_changed = Signal()


class ModuleOff(Exception):
    """The module is off on this website (MODULE_OFF)."""

    def __init__(self, message: str = MODULE_OFF):
        super().__init__(message)
        self.message = message


def is_enabled(module: str) -> bool:
    """Whether `module` is on on the current website (always, for an always-on module).
    KeyError for an undeclared module."""
    from takeone_core.modules.service import _enabled

    return _enabled(module)


def require_enabled(module: str) -> None:
    """Raises ModuleOff while `module` is off on the current website."""
    if not is_enabled(module):
        raise ModuleOff()


def values(module: str) -> dict:
    """The module's settings: the defaults merged with what is stored."""
    from takeone_core.modules.service import _values

    return _values(module)


Every = Literal["hourly", "daily"]
_SWEEP_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")


@dataclass(frozen=True)
class Sweep:
    """Regular work inside each website (`ModuleDeclaration.sweeps`), which core schedules:
    `run()` does it for the current website; every active one is visited `every` so often. It
    may run twice at once, so it checks each row again under a lock before changing it.

    Work that a website seldom has is asked for when it arises (`visit_me`), with a full
    round as the net. `run` then answers when this website needs it next, or None, and is
    called again at that time."""

    name: str
    every: Every
    run: Callable[[], datetime | None]
    while_off: bool = True  # also while the module is off on the website
    suspended: bool = False  # also on suspended websites: for whatever deletes

    def __post_init__(self):
        if not _SWEEP_NAME.fullmatch(self.name):
            raise ValueError(f"a sweep's name must match {_SWEEP_NAME.pattern}: {self.name!r}")
        if self.every not in get_args(Every):
            raise ValueError(f"sweep {self.name}: every must be one of {get_args(Every)}")


def visit_me(sweep: str, due: datetime) -> None:
    """Have the sweep `sweep` ("<module>.<its name>") run on the current website within a
    minute or two after `due`; of two times asked for, the earlier counts. It belongs to the
    current transaction: rolled back, nothing was asked. Call it last there, after the other
    rows are locked. ValueError for a sweep nobody declares."""
    from takeone_core.tenancy.visits import ask

    ask(sweep, due)
