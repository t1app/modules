"""The ways to sign in. This package says what a way is (`base.SignInMethod`) and which there are
(`INSTALLED`); each one is a subpackage with everything of its own: its rules, its tables
(`models.py`), its addresses (`site.py`) and what the owner can switch (`method.METHOD`).
Nothing outside a method's own folder knows how it works.

A new one (Google, GitHub) is a folder here, its name in INSTALLED, a migration when it has
tables, and its form in the kit (`packages/kit/src/modules/visitors/methods/`)."""

import functools
from importlib import import_module

from takeone_core.contracts.modules import values

from .base import Proof, SignInMethod

__all__ = ["INSTALLED", "Proof", "SignInMethod", "get", "installed", "is_offered", "offered"]

INSTALLED = ("email_code", "password")  # the order in which a website shows them


@functools.cache
def installed() -> tuple[SignInMethod, ...]:
    return tuple(import_module(f"{__name__}.{folder}.method").METHOD for folder in INSTALLED)


def get(name: str) -> SignInMethod:
    """The method `name` (KeyError when there is none)."""
    return {method.name: method for method in installed()}[name]


def offered() -> list[SignInMethod]:
    """Those the website's owner has switched on. With none, the first one all the same: a
    sign-in without a way in would lock every visitor out."""
    settings = values("visitors")
    return [m for m in installed() if settings[m.setting.key]] or [installed()[0]]


def is_offered(name: str) -> bool:
    return any(method.name == name for method in offered())
